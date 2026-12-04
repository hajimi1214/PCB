// Shared fixed source for drawing_state / apply_drawing_batch, never caller code.
const a = __CLI__.args;
const api = typeof eda === "undefined" ? null : eda;
const fail = (status, reason, extra = {}) => ({ok: false, status, reason, ...extra});
const need = (g, m) => { if (typeof api?.[g]?.[m] !== "function") throw new Error(`Missing ${g}.${m}`); };
const state = (o, key) => {
  const fn = `getState_${key}`;
  if (typeof o?.[fn] !== "function") throw new Error(`Missing ${fn}`);
  return o[fn]();
};
const guard = async () => {
  need("dmt_SelectControl", "getCurrentDocumentInfo");
  const d = await api.dmt_SelectControl.getCurrentDocumentInfo();
  if (d?.uuid !== a.pcb_uuid || d.documentType !== 3 || d.parentProjectUuid !== a.expected_project_uuid)
    throw new Error("Target changed");
};
const hash = async text => {
  if (!globalThis.crypto?.subtle) throw new Error("SHA-256 unavailable");
  const digest = await globalThis.crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, "0")).join("");
};
const stableJson = value => {
  if (Array.isArray(value)) return value.map(stableJson);
  if (value && typeof value === "object")
    return Object.fromEntries(Object.keys(value).sort().map(key => [key, stableJson(value[key])]));
  return value;
};
const canonicalSource = text => text.split("\n").map(line => {
  const carriageReturn = line.endsWith("\r") ? "\r" : "";
  const record = carriageReturn ? line.slice(0,-1) : line;
  if (!record) return carriageReturn;
  const split = record.indexOf("||");
  if (split < 0) return `${record}${carriageReturn}`;
  const hasTerminator = record.endsWith("|");
  try {
    const shell = JSON.parse(record.slice(0,split));
    const body = JSON.parse(record.slice(split+2,hasTerminator ? -1 : undefined));
    return `${JSON.stringify(stableJson(shell))}||${JSON.stringify(stableJson(body))}${hasTerminator ? "|" : ""}${carriageReturn}`;
  } catch (_) {
    return `${record}${carriageReturn}`;
  }
}).join("\n");
const semanticSourceHash = async text => hash(canonicalSource(text));
const nonPourSourceHash = async text => {
  const rows = canonicalSource(text).split("\n").filter(line => {
    const split = line.indexOf("||");
    if (split < 0) return true;
    try { return JSON.parse(line.slice(0, split)).type !== "POURED"; }
    catch (_) { return true; }
  });
  return hash(rows.join("\n"));
};
const source = async () => {
  await guard(); need("sys_FileManager", "getDocumentSource");
  const text = await api.sys_FileManager.getDocumentSource();
  await guard();
  if (typeof text !== "string" || !text.length || new TextEncoder().encode(text).length > 8*1024*1024)
    throw new Error("PCB source absent or exceeds 8 MiB local limit");
  const newline=text.indexOf("\n"),lineEnd=newline<0?text.length:newline;
  const rawHead=text.slice(0,lineEnd).replace(/\r$/,"");
  const tail=newline<0?"":text.slice(newline);
  const split=rawHead.indexOf("||");
  if(split<0)throw new Error("PCB source DOCHEAD delimiter is missing");
  let shell,body;
  try{shell=JSON.parse(rawHead.slice(0,split));body=JSON.parse(rawHead.slice(split+2).replace(/\|$/,""));}
  catch(_){throw new Error("PCB source DOCHEAD is malformed");}
  if(shell?.type!=="DOCHEAD"||body?.uuid!==a.pcb_uuid)throw new Error("PCB source DOCHEAD does not match the target UUID");
  // EDA may refresh DOCHEAD export metadata while the design records remain unchanged.
  delete body.updateTime;
  delete body.client;
  delete body.version;
  return `${JSON.stringify(shell)}||${JSON.stringify(body)}|${tail}`;
};
const semanticPcbHead = (text, pcbUuid) => {
  if (typeof text !== "string" || new TextEncoder().encode(text).length > 8 * 1024 * 1024)
    throw new Error("PCB source is absent or exceeds 8 MiB");
  const newline=text.indexOf("\n"),lineEnd=newline<0?text.length:newline;
  const head=text.slice(0,lineEnd).replace(/\r$/,""),split=head.indexOf("||");
  if(split<0)throw new Error("PCB DOCHEAD delimiter is missing");
  const body=JSON.parse(head.slice(split+2).replace(/\|$/,""));
  if(body?.uuid!==pcbUuid)throw new Error("PCB DOCHEAD identity differs from the exact target");
  delete body.updateTime;delete body.client;delete body.version;
  return JSON.stringify(stableJson(body));
};
const libraryReference = value => {
  if(value==null)return null;
  const rawUuid=value.uuid;
  const uuid=typeof rawUuid==="string"?rawUuid:
    rawUuid&&typeof rawUuid==="object"&&typeof rawUuid.uuid==="string"?rawUuid.uuid:null;
  const rawLibraryUuid=value.libraryUuid;
  const libraryUuid=typeof rawLibraryUuid==="string"?rawLibraryUuid:
    rawLibraryUuid&&typeof rawLibraryUuid==="object"&&typeof rawLibraryUuid.uuid==="string"?rawLibraryUuid.uuid:null;
  return {uuid,libraryUuid,name:value.name??null};
};
const component = async (obj,padRecords) => {
  const id = state(obj, "PrimitiveId");
  if (typeof obj.getAllPins !== "function") throw new Error("Physical pads unavailable");
  if(typeof obj.getState_Component!=="function"||typeof obj.getState_Footprint!=="function")
    throw new Error("Device/footprint associations unavailable");
  await guard(); const physical = await obj.getAllPins(); await guard();
  if (!Array.isArray(physical)) throw new Error("Invalid pads");
  const device=libraryReference(obj.getState_Component()),footprint=libraryReference(obj.getState_Footprint());
  return {id, designator: state(obj,"Designator") ?? null, x:state(obj,"X"), y:state(obj,"Y"),
    rotation:state(obj,"Rotation"), layer:state(obj,"Layer"), locked:state(obj,"PrimitiveLock"),device,footprint,
    pads: physical.map(p => ({id:state(p,"PrimitiveId"), number:state(p,"PadNumber"),
      net:state(p,"Net") ?? null, x:state(p,"X"), y:state(p,"Y"), layer:state(p,"Layer"),
      pad_shape:state(p,"Pad") ?? null,hole:normalizedNativeHole(p,padRecords,state(obj,"Designator")),metallization:state(p,"Metallization"),
      pad_type:state(p,"PadType"),special_pad:state(p,"SpecialPad") ?? null}))};
};
const nativePadRecords = text => {
  const records=new Map();
  let documentUuid=null,documentType=null;
  for(const line of text.split("\n")){
    const split=line.indexOf("||");
    if(split<0)continue;
    const head=line.slice(0,split).replace(/\r$/,"");
    let shell,body;
    try{
      shell=JSON.parse(head);
      if(shell?.type!=="PAD"&&shell?.type!=="DOCHEAD")continue;
      body=JSON.parse(line.slice(split+2).replace(/\|\r?$/,""));
    }catch(_){throw new Error("Native PCB PAD record is malformed");}
    if(shell.type==="DOCHEAD"){
      if(typeof body?.uuid!=="string"||typeof body?.docType!=="string")throw new Error("Native library DOCHEAD is incomplete");
      if(documentUuid!==null&&(documentUuid!==body.uuid||documentType!==body.docType))
        throw new Error("Native library source contains multiple document identities");
      documentUuid=body.uuid;documentType=body.docType;continue;
    }
    if(typeof shell.id!=="string"||!shell.id||records.has(shell.id))
      throw new Error("Native PCB Pad primitive IDs are absent or duplicated");
    records.set(shell.id,body);
  }
  return {document_uuid:documentUuid,document_type:documentType,records};
};
const footprintPadSource = async (footprint,projectLibrary,systemLibrary) => {
  if(!footprint||typeof footprint.uuid!=="string"||typeof api?.lib_Footprint?.getDocumentSource!=="function")return null;
  const libraries=[footprint.libraryUuid,projectLibrary,systemLibrary,undefined]
    .filter((value,index,values)=>values.findIndex(candidate=>candidate===value)===index);
  for(const library of libraries){
    let source;
    try{source=await api.lib_Footprint.getDocumentSource(footprint.uuid,library);}catch(_){continue;}
    if(typeof source!=="string"||!source.length||new TextEncoder().encode(source).length>4*1024*1024)continue;
    let parsed;
    try{parsed=nativePadRecords(source);}catch(_){continue;}
    if(parsed.document_uuid!==footprint.uuid||parsed.document_type!=="FOOTPRINT"||parsed.records.size===0)continue;
    return {records:parsed.records,library_uuid:library??null,source_sha256:await hash(source)};
  }
  return null;
};
const normalizedNativeHole = (pad,records,designator) => {
  const getterHole=state(pad,"Hole");
  const primitiveId=state(pad,"PrimitiveId");
  let native=records.get(primitiveId);
  if(!native){
    const matching=[...records.entries()].filter(([nativeId])=>primitiveId.endsWith(nativeId));
    if(matching.length>1)throw new Error("Native PCB Pad identity is ambiguous");
    native=matching[0]?.[1];
  }
  if(!native){
    if(records.size>0)throw new Error("Physical Pad cannot be matched to its exact native PCB PAD record");
    return getterHole;
  }
  const nativeHole=native.hole;
  if(nativeHole==null){
    if(getterHole==null)return null;
    throw new Error("Pad hole getter disagrees with its native source record");
  }
  const kind=nativeHole.holeType,width=nativeHole.width,height=nativeHole.height;
  if(typeof kind!=="string"||!Number.isFinite(width)||!Number.isFinite(height)||width<=0||height<=0||
      !Array.isArray(getterHole)||getterHole[0]!==kind||
      !getterHole.slice(1).every(value=>typeof value==="number"&&Number.isFinite(value)&&value>0))
    throw new Error("Pad hole geometry is absent or malformed in the EDA getter/native source");
  const getterWidths=getterHole.slice(1),major=Math.max(width,height),minor=Math.min(width,height);
  const isRound=Math.abs(width-height)<=1e-6;
  const getterMatches=[1,10].some(scale=>isRound?
    getterWidths.every(value=>Math.abs(value*scale-width)<=0.01):
    getterWidths.every(value=>Math.abs(value*scale-minor)<=0.01));
  if(!getterMatches)
    throw new Error(`Pad hole getter units do not match native Footprint Pad ${primitiveId} on ${designator} (native ${width} x ${height}, getter ${getterWidths.join(" x ")})`);
  return isRound?[kind,width]:["OVAL",major,minor];
};
const capture = async () => {
  const before = await source();
  need("pcb_PrimitiveComponent","getAll");need("pcb_Layer","getAllLayers");need("pcb_Net","getAllNetsName");
  const objects = await api.pcb_PrimitiveComponent.getAll(); await guard();
  if (!Array.isArray(objects) || objects.length > 1000) throw new Error("Component count unsupported");
  const projectLibrary=typeof api?.lib_LibrariesList?.getProjectLibraryUuid==="function"?
    await api.lib_LibrariesList.getProjectLibraryUuid():undefined;
  const systemLibrary=typeof api?.lib_LibrariesList?.getSystemLibraryUuid==="function"?
    await api.lib_LibrariesList.getSystemLibraryUuid():undefined;
  const footprintSources=new Map();
  for(const obj of objects){
    const footprint=state(obj,"Footprint");
    if(!footprint||typeof footprint.uuid!=="string"||footprintSources.has(footprint.uuid))continue;
    footprintSources.set(footprint.uuid,await footprintPadSource(footprint,projectLibrary,systemLibrary));
    await guard();
  }
  const components = [];
  for (const obj of objects){
    const footprint=state(obj,"Footprint");
    components.push(await component(obj,footprintSources.get(footprint?.uuid)?.records??new Map()));
  }
  const layers = await api.pcb_Layer.getAllLayers(); await guard();
  const nets = await api.pcb_Net.getAllNetsName(); await guard();
  if (!Array.isArray(layers) || !Array.isArray(nets)) throw new Error("Invalid layers/nets");
  let outlinePrimitiveIds = null;
  let visualGeometry = null;
  let boardOutlineGeometry = null;
  if (typeof api.pcb_PrimitivePolyline?.getAll === "function") {
    const polylines = await api.pcb_PrimitivePolyline.getAll(); await guard();
    if (!Array.isArray(polylines) || polylines.length > 50000) throw new Error("Polyline response is invalid or too large");
    const outlines=polylines.filter(polyline=>state(polyline,"Layer")===11);
    outlinePrimitiveIds = outlines.map(outline => state(outline,"PrimitiveId")).sort();
    if(outlinePrimitiveIds.length>128)throw new Error("Board-outline response exceeds the local limit");
    boardOutlineGeometry=[];
    for(const outline of outlines){
      if(typeof outline.getState_Polygon!=="function"||typeof outline.getState_LineWidth!=="function")
        throw new Error("Board-outline polygon readback API is incomplete");
      const polygon=outline.getState_Polygon();
      const source=polygon&&typeof polygon.getSource==="function"?polygon.getSource():
        Array.isArray(polygon)?polygon:null;
      if(!Array.isArray(source)||source.length>10000)
        throw new Error("Board-outline polygon source is absent or exceeds the local limit");
      boardOutlineGeometry.push({primitive_id:state(outline,"PrimitiveId"),layer:11,
        line_width:outline.getState_LineWidth(),polygon_source:source});
      await guard();
    }
  }
  const readPrimitiveRows = async(group,method,label,max) => {
    if(typeof api?.[group]?.[method]!=="function")return null;
    const rows=await api[group][method]();await guard();
    if(!Array.isArray(rows)||rows.length>max)throw new Error(`${label} inventory is invalid or exceeds the local limit`);
    return rows;
  };
  const tracks=await readPrimitiveRows("pcb_PrimitiveLine","getAll","Track",100000);
  const vias=await readPrimitiveRows("pcb_PrimitiveVia","getAll","Via",20000);
  const pours=await readPrimitiveRows("pcb_PrimitivePour","getAll","Copper-pour",10000);
  if(tracks!==null||vias!==null||pours!==null)
    visualGeometry={track_count:tracks?.length??null,via_count:vias?.length??null,pour_outline_count:pours?.length??null,
      board_outline_ids:outlinePrimitiveIds};
  const after = await source();
  if (before !== after) throw new Error("PCB changed while taking snapshot");
  return {source:before, source_sha256:await hash(before), semantic_source_sha256:await semanticSourceHash(before),
    non_pour_semantic_source_sha256:await nonPourSourceHash(before),
    components,layers,nets,footprint_geometry_sources:[...footprintSources.entries()].map(([uuid,source])=>({uuid,
      status:source?"observed":"unavailable",library_uuid:source?.library_uuid??null,source_sha256:source?.source_sha256??null})),
    outline_layer:layers.find(layer=>layer.id===11) ?? null,
    outline_primitive_ids:outlinePrimitiveIds,board_outline_geometry:boardOutlineGeometry,
    visual_geometry:visualGeometry,units:"mil"};
};
