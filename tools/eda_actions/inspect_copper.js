// Inspect existing native copper-pour and poured-region state on one exact PCB.
const a=__CLI__.args||{};
const api=typeof eda==="undefined"?null:eda;
const fail=(status,reason,extra={})=>({ok:false,status,read_only:true,reason,...extra});
const has=(group,method)=>typeof api?.[group]?.[method]==="function";
const guard=async()=>{
  const project=await api.dmt_Project.getCurrentProjectInfo();
  const document=await api.dmt_SelectControl.getCurrentDocumentInfo();
  if(project?.uuid!==a.expected_project_uuid||document?.uuid!==a.pcb_uuid||document?.documentType!==3||
      document?.parentProjectUuid!==project.uuid)throw new Error("Project or focused PCB identity changed");
  const boards=await api.dmt_Board.getAllBoardsInfo();
  if(!Array.isArray(boards)||boards.filter(board=>board?.parentProjectUuid===project.uuid&&board?.pcb?.uuid===a.pcb_uuid).length!==1)
    throw new Error("Target PCB is not uniquely associated with a Board");
};
const stableJson=value=>{
  if(Array.isArray(value))return value.map(stableJson);
  if(value&&typeof value==="object")return Object.fromEntries(Object.keys(value).sort().map(key=>[key,stableJson(value[key])]));
  return value;
};
const canonicalSource=text=>text.split("\n").map(line=>{
  const carriageReturn=line.endsWith("\r")?"\r":"";
  const record=carriageReturn?line.slice(0,-1):line;
  if(!record)return carriageReturn;
  const split=record.indexOf("||");
  if(split<0)return `${record}${carriageReturn}`;
  const terminated=record.endsWith("|");
  try{
    const shell=JSON.parse(record.slice(0,split));
    const body=JSON.parse(record.slice(split+2,terminated?-1:undefined));
    return `${JSON.stringify(stableJson(shell))}||${JSON.stringify(stableJson(body))}${terminated?"|":""}${carriageReturn}`;
  }catch(_){return `${record}${carriageReturn}`;}
}).join("\n");
const sourceDigest=async text=>{
  const digest=await globalThis.crypto.subtle.digest("SHA-256",new TextEncoder().encode(text));
  return Array.from(new Uint8Array(digest),byte=>byte.toString(16).padStart(2,"0")).join("");
};
const structuralSource=async text=>{
  const rows=canonicalSource(text).split("\n").filter(line=>{
    const split=line.indexOf("||");
    if(split<0)return true;
    try{return JSON.parse(line.slice(0,split)).type!=="POURED";}
    catch(_){return true;}
  });
  return sourceDigest(rows.join("\n"));
};
const readSource=async()=>{
  await guard();
  if(!has("sys_FileManager","getDocumentSource"))throw new Error("sys_FileManager.getDocumentSource is absent");
  const text=await api.sys_FileManager.getDocumentSource();await guard();
  if(typeof text!=="string"||!text||new TextEncoder().encode(text).length>8*1024*1024)
    throw new Error("PCB document source is absent or too large");
  const first=text.slice(0,text.indexOf("\n")<0?text.length:text.indexOf("\n")).replace(/\r$/g,"");
  const split=first.indexOf("||");
  if(split<0)throw new Error("PCB DOCHEAD is malformed");
  let header;
  try{header=JSON.parse(first.slice(split+2).replace(/\|$/,""));}
  catch(_){throw new Error("PCB DOCHEAD is malformed");}
  if(header?.uuid!==a.pcb_uuid)throw new Error("PCB DOCHEAD UUID differs from the requested target");
  delete header.updateTime;delete header.client;delete header.version;
  const newline=text.indexOf("\n");
  return `${JSON.stringify(stableJson(JSON.parse(first.slice(0,split))))}||${JSON.stringify(stableJson(header))}|\n${newline<0?"":text.slice(newline+1)}`;
};
try{
  if(typeof a.pcb_uuid!=="string"||!a.pcb_uuid||typeof a.expected_project_uuid!=="string"||!a.expected_project_uuid)
    return fail("rejected","Exact project and PCB UUIDs are required");
  for(const [group,method] of [["dmt_Project","getCurrentProjectInfo"],["dmt_SelectControl","getCurrentDocumentInfo"],
    ["dmt_Board","getAllBoardsInfo"],["pcb_PrimitivePour","getAll"],["pcb_Layer","getAllLayers"]])
    if(!has(group,method))return fail("unsupported",`${group}.${method} is absent`);
  await guard();
  const layers=await api.pcb_Layer.getAllLayers();await guard();
  const pours=await api.pcb_PrimitivePour.getAll();await guard();
  if(!Array.isArray(layers)||layers.length>1024||!Array.isArray(pours)||pours.length>10000)
    return fail("unsupported","Layer or copper-pour inventory is malformed",{
      layer_response_type:Array.isArray(layers)?"array":typeof layers,layer_count:Array.isArray(layers)?layers.length:null,
      pour_response_type:Array.isArray(pours)?"array":typeof pours,pour_count:Array.isArray(pours)?pours.length:null});
  const selectedPours=a.pour_id===undefined?pours:pours.filter(pour=>pour?.getState_PrimitiveId?.()===a.pour_id);
  if(a.pour_id!==undefined&&selectedPours.length!==1)return fail("target_mismatch","Requested pour identity is absent or ambiguous");
  const rows=[];
  for(const pour of selectedPours){
    if(typeof pour?.getState_PrimitiveId!=="function"||typeof pour?.getState_Layer!=="function"||
        typeof pour?.getState_Net!=="function")return fail("unsupported","Copper-pour state getters are incomplete");
    let poured=undefined;
    if(typeof pour.getCopperRegion==="function"){
      poured=await pour.getCopperRegion();await guard();
    }
    let fills=[];
    if(poured&&typeof poured.getState_PourFills==="function")fills=poured.getState_PourFills();
    if(!Array.isArray(fills))return fail("unsupported","Copper-pour fill data is malformed");
    rows.push({primitive_id:pour.getState_PrimitiveId(),layer:pour.getState_Layer(),net:pour.getState_Net(),
      name:typeof pour.getState_PourName==="function"?pour.getState_PourName():null,
      instance_rebuild_supported:typeof pour.rebuildCopperRegion==="function",
      fill_readback_supported:typeof pour.getCopperRegion==="function",
      poured_object_present:Boolean(poured),
      poured_state_getters:poured?{primitive_id:typeof poured.getState_PrimitiveId==="function",
        pour_primitive_id:typeof poured.getState_PourPrimitiveId==="function",
        layer:typeof poured.getState_Layer==="function",pour_fills:typeof poured.getState_PourFills==="function"}:null,
      poured_primitive_type:poured&&typeof poured.getState_PrimitiveType==="function"?poured.getState_PrimitiveType():null,
      current_fill_count:fills.length,currently_filled_count:fills.filter(fill=>fill?.fill===true).length,
      unknown_fill_count:fills.filter(fill=>fill?.fill!==true&&fill?.fill!==false).length});
  }
  let pouredCount=null,internalLayers=layers.filter(layer=>layer?.type==="PLANE"&&layer.layerStatus!==0).map(layer=>layer.id);
  if(has("pcb_PrimitivePoured","getAll")){
    const all=await api.pcb_PrimitivePoured.getAll();await guard();
    if(!Array.isArray(all)||all.length>100000)return fail("unsupported","Poured-region inventory is invalid or too large");
    pouredCount=all.length;
  }
  let copperLayerCount=null,physicalStackup=null;
  if(has("pcb_Layer","getTheNumberOfCopperLayers")){
    copperLayerCount=await api.pcb_Layer.getTheNumberOfCopperLayers();await guard();
    if(!Number.isInteger(copperLayerCount)||copperLayerCount<1||copperLayerCount>32)
      return fail("unsupported","Native copper-layer count is malformed");
  }
  if(has("pcb_Layer","getStackup")){
    physicalStackup=await api.pcb_Layer.getStackup();await guard();
    if(physicalStackup!==undefined&&physicalStackup!==null&&
       (typeof physicalStackup!=="object"||!Array.isArray(physicalStackup.layers)||physicalStackup.layers.length>64))
      return fail("unsupported","Native physical stackup readback is malformed");
  }
  const documentSource=await readSource();
  return {ok:true,status:"observed",read_only:true,project_uuid:a.expected_project_uuid,pcb_uuid:a.pcb_uuid,
    editor_version:has("sys_Environment","getEditorCurrentVersion")?api.sys_Environment.getEditorCurrentVersion():null,
    source_sha256:await sourceDigest(canonicalSource(documentSource)),
    non_pour_source_sha256:await structuralSource(documentSource),
    copper_layer_count:copperLayerCount,physical_stackup:physicalStackup,
    enabled_copper_layers:layers.filter(layer=>["TOP","BOTTOM","SIGNAL","PLANE"].includes(layer.type)&&layer.layerStatus!==0)
      .map(layer=>({id:layer.id,type:layer.type,layer_status:layer.layerStatus})),
    enabled_internal_plane_layers:internalLayers,pour_outline_count:pours.length,inspected_pour_count:rows.length,poured_region_count:pouredCount,
    all_pours_instance_rebuild_supported:a.pour_id===undefined&&rows.every(row=>row.instance_rebuild_supported),
    all_pours_fill_readback_supported:a.pour_id===undefined&&rows.every(row=>row.fill_readback_supported),pours:rows,
    batch_rebuild_supported:has("pcb_PrimitivePour","rebuildAllCopperRegions"),
    limitation:"Read-only capability inventory. No rebuild or design write was attempted."};
}catch(error){return fail("unavailable",String(error?.message??error));}
