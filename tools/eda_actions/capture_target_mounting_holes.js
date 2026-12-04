// Read only the four source-identified mechanical mounting-hole pads from one exact layout PCB.
const a=__CLI__.args||{};
const api=typeof eda==="undefined"?null:eda;
const fail=(status,reason,extra={})=>({ok:false,status,reason,...extra});
const has=(group,method)=>typeof api?.[group]?.[method]==="function";
const read=(object,name)=>{
  if(typeof object?.[name]!=="function")throw new Error(`UNSUPPORTED_GETTER:${name}`);
  return object[name]();
};
const refs=["MH1","MH2","MH3","MH4"];
const uuid=value=>typeof value==="string"&&/^[0-9a-f]{8,64}$/i.test(value);
for(const [group,method] of [["dmt_Project","getCurrentProjectInfo"],
  ["dmt_SelectControl","getCurrentDocumentInfo"],["dmt_Board","getAllBoardsInfo"],
  ["pcb_PrimitiveComponent","getAll"],["sys_FileManager","getDocumentSource"],
  ["lib_Footprint","getDocumentSource"],["lib_LibrariesList","getProjectLibraryUuid"],
  ["lib_LibrariesList","getSystemLibraryUuid"]])
  if(!has(group,method))return fail("unsupported",`${group}.${method} is absent`);
if(!uuid(a.expected_project_uuid)||!uuid(a.pcb_uuid)||a.expected_document_uuid!==a.pcb_uuid||
   !uuid(a.expected_document_uuid)||typeof a.board_name!=="string"||!a.board_name||
   !uuid(a.schematic_uuid))
  return fail("rejected","Exact project, focused PCB, Board and schematic identities are required");
const stableSource=source=>{
  if(typeof source!=="string"||new TextEncoder().encode(source).length>32*1024*1024)
    throw new Error("PCB source is absent or exceeds 32 MiB");
  const newline=source.indexOf("\n"),head=source.slice(0,newline<0?source.length:newline).replace(/\r$/,""),split=head.indexOf("||");
  if(split<0)throw new Error("PCB DOCHEAD delimiter is missing");
  const shell=JSON.parse(head.slice(0,split)),body=JSON.parse(head.slice(split+2).replace(/\|$/,""));
  if(shell?.type!=="DOCHEAD"||body?.uuid!==a.pcb_uuid)throw new Error("PCB source UUID differs from the exact target");
  delete body.updateTime;delete body.client;delete body.version;
  return JSON.stringify(shell)+"||"+JSON.stringify(body)+"|"+(newline<0?"":source.slice(newline));
};
const hash=async text=>{
  const bytes=await globalThis.crypto.subtle.digest("SHA-256",new TextEncoder().encode(text));
  return Array.from(new Uint8Array(bytes),byte=>byte.toString(16).padStart(2,"0")).join("");
};
const nativeFootprintPads=(source,expectedFootprintUuid)=>{
  const records=new Map();
  let matchedDocument=false;
  for(const line of source.split("\n")){
    const split=line.indexOf("||");if(split<0)continue;
    let shell,body;
    try{
      shell=JSON.parse(line.slice(0,split).replace(/\r$/,""));
    if(shell?.type!=="DOCHEAD"&&shell?.type!=="PAD")continue;
      body=JSON.parse(line.slice(split+2).replace(/\|\r?$/,""));
    }catch(_){throw new Error("Native PCB PAD record is malformed");}
    if(shell.type==="DOCHEAD"){
      if(body?.docType!=="FOOTPRINT"||body?.uuid!==expectedFootprintUuid)
        throw new Error("Footprint library source identity differs from the exact target");
      matchedDocument=true;
      continue;
    }
    if(typeof shell.id!=="string"||!shell.id||records.has(shell.id))throw new Error("Native footprint PAD IDs are absent or duplicated");
    records.set(shell.id,body);
  }
  if(!matchedDocument||records.size===0)throw new Error("Exact footprint library source contains no readable PAD records");
  return records;
};
const nativePadFor=(primitiveId,records)=>{
  const exact=records.get(primitiveId);if(exact)return exact;
  const matches=[...records.entries()].filter(([nativeId])=>primitiveId.endsWith(nativeId));
  if(matches.length!==1)return null;
  return matches[0][1];
};
try{
  const project=await api.dmt_Project.getCurrentProjectInfo();
  const focus=await api.dmt_SelectControl.getCurrentDocumentInfo();
  if(project?.uuid!==a.expected_project_uuid||focus?.uuid!==a.pcb_uuid||
      focus?.parentProjectUuid!==project.uuid||focus?.documentType!==3)
    return fail("target_mismatch","The exact target PCB must be focused in the expected project");
  const boards=await api.dmt_Board.getAllBoardsInfo();
  const matches=Array.isArray(boards)?boards.filter(board=>board?.parentProjectUuid===project.uuid&&
    board?.name===a.board_name&&board?.pcb?.uuid===a.pcb_uuid&&board?.schematic?.uuid===a.schematic_uuid):[];
  if(matches.length!==1)return fail("target_mismatch","The exact PCB is not uniquely associated with the requested Board/SCH");
  const sourceBefore=stableSource(await api.sys_FileManager.getDocumentSource());
  const components=await api.pcb_PrimitiveComponent.getAll();
  if(!Array.isArray(components)||components.length>1000)
    return fail("unsupported","PCB component inventory is invalid or exceeds 1000 objects");
  const selected=new Map(),footprintReferences=new Map();
  for(const component of components){
    const designator=read(component,"getState_Designator");
    if(!refs.includes(designator))continue;
    if(selected.has(designator))return fail("comparison_failed","Mounting-hole designator is duplicated",{designator});
    if(typeof component.getAllPins!=="function")return fail("unsupported","Mounting-hole component has no physical-pad reader",{designator});
    const pads=await component.getAllPins();
    if(!Array.isArray(pads)||pads.length!==1)return fail("comparison_failed","Mounting-hole component must have exactly one NPTH pad",{designator});
    const pad=pads[0];
    const x=read(pad,"getState_X"),y=read(pad,"getState_Y"),hole=read(pad,"getState_Hole");
    const number=read(pad,"getState_PadNumber"),padType=read(pad,"getState_PadType"),
      metallization=read(pad,"getState_Metallization"),layer=read(pad,"getState_Layer");
    if(!Number.isFinite(x)||!Number.isFinite(y)||!Array.isArray(hole)||hole.length<3||
        number!==""||metallization!==false)
      return fail("comparison_failed","Mounting-hole primitive is not an exact unnumbered non-plated hole",{designator});
    const footprint=read(component,"getState_Footprint");
    if(!footprint||!uuid(footprint.uuid))return fail("comparison_failed","Mounting-hole component has no exact Footprint UUID",{designator});
    const priorFootprint=footprintReferences.get(footprint.uuid);
    if(priorFootprint&&priorFootprint.libraryUuid!==footprint.libraryUuid)
      return fail("comparison_failed","One Footprint UUID resolved to inconsistent library identities",{designator});
    footprintReferences.set(footprint.uuid,footprint);
    const padId=read(pad,"getState_PrimitiveId");
    selected.set(designator,{designator,component_primitive_id:read(component,"getState_PrimitiveId"),
      pad_primitive_id:padId,pad_number:number,x,y,units:"mil",api_hole:hole,
      pad_type:padType,metallization,layer,footprint_uuid:footprint.uuid,
      net:read(pad,"getState_Net")??null});
  }
  const missing=refs.filter(ref=>!selected.has(ref));
  if(missing.length)return fail("comparison_failed","One or more source-identified mounting holes are absent",{missing_designators:missing});
  if(footprintReferences.size!==1)return fail("comparison_failed","RP2040 mounting holes do not share one exact Footprint source");
  const footprintReference=[...footprintReferences.values()][0];
  const projectLibraryUuid=await api.lib_LibrariesList.getProjectLibraryUuid();
  const systemLibraryUuid=await api.lib_LibrariesList.getSystemLibraryUuid();
  const libraryCandidates=[footprintReference.libraryUuid,projectLibraryUuid,systemLibraryUuid,undefined]
    .filter((value,index,values)=>values.findIndex(candidate=>candidate===value)===index);
  let footprintSource,footprintLibraryUuid=null;
  for(const libraryUuid of libraryCandidates){
    try{footprintSource=await api.lib_Footprint.getDocumentSource(footprintReference.uuid,libraryUuid);}catch(_){footprintSource=undefined;}
    if(typeof footprintSource==="string"&&footprintSource.length){footprintLibraryUuid=libraryUuid??null;break;}
  }
  if(typeof footprintSource!=="string")return fail("unavailable","Exact mounting-hole Footprint library source is unavailable");
  const nativePadRecords=nativeFootprintPads(footprintSource,footprintReference.uuid);
  for(const ref of refs){
    const feature=selected.get(ref),native=nativePadFor(feature.pad_primitive_id,nativePadRecords),nativeHole=native?.hole;
    if(!native||native.num!==feature.pad_number||!nativeHole||nativeHole.holeType!==feature.api_hole[0]||
        !Number.isFinite(nativeHole.width)||!Number.isFinite(nativeHole.height)||
        nativeHole.width<=0||nativeHole.height<=0)
      return fail("comparison_failed","Mounting-hole physical Pad does not match its exact library Footprint Pad",{designator:ref});
    const widthScale=nativeHole.width/feature.api_hole[1],heightScale=nativeHole.height/feature.api_hole[2];
    if(!Number.isFinite(widthScale)||!Number.isFinite(heightScale)||widthScale<=0||heightScale<=0||
        Math.abs(widthScale-heightScale)>1e-6*Math.max(1,widthScale,heightScale)||
        ![1,10].some(scale=>Math.abs(widthScale-scale)<=1e-6))
      return fail("comparison_failed","EDA Pad hole getter units disagree with its exact library Footprint source",{designator:ref});
    feature.hole=[nativeHole.holeType,nativeHole.width,nativeHole.height];
    feature.hole_units="mil";
    feature.api_hole_getter_scale_to_native=widthScale;
    delete feature.api_hole;
    delete feature.footprint_uuid;
  }
  const sourceAfter=stableSource(await api.sys_FileManager.getDocumentSource());
  const finalProject=await api.dmt_Project.getCurrentProjectInfo();
  const finalFocus=await api.dmt_SelectControl.getCurrentDocumentInfo();
  if(sourceAfter!==sourceBefore||finalProject?.uuid!==project.uuid||finalFocus?.uuid!==a.pcb_uuid||
      finalFocus?.parentProjectUuid!==project.uuid||finalFocus?.documentType!==3)
    return fail("target_mismatch","Target PCB source, project or focus changed during mechanical hole capture");
  return {ok:true,status:"observed",read_only:true,project_uuid:project.uuid,pcb_uuid:a.pcb_uuid,
    board_name:a.board_name,schematic_uuid:a.schematic_uuid,source_document_sha256:await hash(sourceBefore),
    footprint_uuid:footprintReference.uuid,footprint_library_uuid:footprintLibraryUuid,
    footprint_source_sha256:await hash(footprintSource),
    units:"mil",coordinate_semantics:"observed_current_native_pad_centers",
    mechanical_features:refs.map(ref=>selected.get(ref)),
    component_pose_data_returned:false,ordinary_component_positions_read:false,route_geometry_read:false,
    source_positions_compared:false,
    limitation:"Coordinates are the current native positions of the four target pads. They were not compared with source-board hole centers or an approved enclosure, and do not establish board outline, connector access, copper keepouts beyond source declarations, or a complete placement coordinate frame."};
}catch(error){return fail("unavailable",String(error?.message??error));}
