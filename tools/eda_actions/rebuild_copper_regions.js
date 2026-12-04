// Rebuild all native pour and plane fills in the exact managed copy.
const a=__CLI__.args||{};
const api=typeof eda==="undefined"?null:eda;
const fail=(status,reason,extra={})=>({ok:false,status,reason,...extra});
const need=(group,method)=>{if(typeof api?.[group]?.[method]!=="function")throw new Error(`${group}.${method} is absent`);};
const guard=async()=>{
  need("dmt_SelectControl","getCurrentDocumentInfo");
  need("dmt_Project","getCurrentProjectInfo");
  need("dmt_Board","getAllBoardsInfo");
  const [project,doc,boards]=await Promise.all([
    api.dmt_Project.getCurrentProjectInfo(),
    api.dmt_SelectControl.getCurrentDocumentInfo(),
    api.dmt_Board.getAllBoardsInfo()
  ]);
  if(project?.uuid!==a.expected_project_uuid||doc?.uuid!==a.pcb_uuid||doc?.documentType!==3||
      doc?.parentProjectUuid!==project.uuid||!Array.isArray(boards))throw new Error("Target project/document identity changed");
  const associated=boards.filter(board=>board?.parentProjectUuid===project.uuid&&board?.pcb?.uuid===a.pcb_uuid);
  if(associated.length!==1)throw new Error("Target PCB is not uniquely associated with one Board");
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
const source=async()=>{
  await guard();need("sys_FileManager","getDocumentSource");
  const text=await api.sys_FileManager.getDocumentSource();await guard();
  if(typeof text!=="string"||!text||new TextEncoder().encode(text).length>8*1024*1024)
    throw new Error("PCB source is absent or exceeds the local limit");
  const first=text.slice(0,text.indexOf("\n")<0?text.length:text.indexOf("\n")).replace(/\r$/g,"");
  const split=first.indexOf("||");
  if(split<0)throw new Error("PCB DOCHEAD is malformed");
  let header;
  try{header=JSON.parse(first.slice(split+2).replace(/\|$/,""));}
  catch(_){throw new Error("PCB DOCHEAD is malformed");}
  if(header?.uuid!==a.pcb_uuid)throw new Error("PCB DOCHEAD UUID differs from the requested target");
  delete header.updateTime;delete header.client;delete header.version;
  const newline=text.indexOf("\n");
  const body=newline<0?"":text.slice(newline+1);
  return `${JSON.stringify(stableJson(JSON.parse(first.slice(0,split))))}||${JSON.stringify(stableJson(header))}|\n${body}`;
};
const hash=async text=>{
  if(!globalThis.crypto?.subtle)throw new Error("SHA-256 unavailable");
  const value=await globalThis.crypto.subtle.digest("SHA-256",new TextEncoder().encode(text));
  return Array.from(new Uint8Array(value),byte=>byte.toString(16).padStart(2,"0")).join("");
};
const structuralSourceHash=async text=>{
  const rows=canonicalSource(text).split("\n").filter(line=>{
    const split=line.indexOf("||");
    if(split<0)return true;
    try{return JSON.parse(line.slice(0,split)).type!=="POURED";}
    catch(_){return true;}
  });
  return hash(rows.join("\n"));
};
const readFills=async()=>{
  need("pcb_PrimitivePour","getAll");need("pcb_PrimitivePoured","getAll");
  need("pcb_Layer","getAllLayers");
  const layers=await api.pcb_Layer.getAllLayers();await guard();
  const pours=await api.pcb_PrimitivePour.getAll();await guard();
  const poured=await api.pcb_PrimitivePoured.getAll();await guard();
  if(!Array.isArray(layers)||layers.length>128||!Array.isArray(pours)||pours.length>10000||!Array.isArray(poured)||poured.length>100000)
    throw new Error("Native copper-fill inventory is invalid or exceeds the local limit");
  const outlines=pours.map(pour=>{
    if(typeof pour?.getState_PrimitiveId!=="function"||typeof pour?.getState_Layer!=="function"||
        typeof pour?.getState_Net!=="function")throw new Error("Pour identity/layer/net getters are unavailable");
    return {id:pour.getState_PrimitiveId(),layer:pour.getState_Layer(),net:pour.getState_Net()};
  });
  const regions=poured.map(item=>{
    if(typeof item?.getState_PrimitiveId!=="function"||typeof item?.getState_PourPrimitiveId!=="function"||
        typeof item?.getState_Layer!=="function"||typeof item?.getState_PourFills!=="function")
      throw new Error("Poured-region identity/fill getters are unavailable");
    const fills=item.getState_PourFills();
    if(!Array.isArray(fills))throw new Error("Poured-region fill list is invalid");
    const fillStates=fills.map(fill=>({id:fill?.id,filled:fill?.fill===true,fill_value:fill?.fill===false?false:fill?.fill===true?true:null}));
    return {id:item.getState_PrimitiveId(),pour_id:item.getState_PourPrimitiveId()??null,
      layer:item.getState_Layer(),fill_count:fills.length,filled_count:fillStates.filter(fill=>fill.filled).length,
      unknown_fill_count:fillStates.filter(fill=>fill.fill_value===null).length};
  });
  const planeLayers=layers.filter(layer=>layer?.type==="PLANE"&&layer.layerStatus!==0).map(layer=>layer.id);
  return {outlines,regions,planeLayers};
};

let groupId=null;
let groupCommitted=false;
let baselineStructuralSha=null;
let baselineSourceSha=null;
let beforeInventory=null;
try{
  if(typeof a.pcb_uuid!=="string"||!a.pcb_uuid||typeof a.expected_project_uuid!=="string"||!a.expected_project_uuid||
      !/^[0-9a-f]{64}$/.test(a.expected_source_sha256||"")||!/^[0-9a-f]{32}$/.test(a.attempt_id||""))
    return fail("rejected","Exact project/PCB identity, baseline digest and local attempt ID are required");
  await guard();need("pcb_PrimitivePour","rebuildAllCopperRegions");
  need("pcb_Document","beginCommandGroup");need("pcb_Document","commitCommandGroup");need("pcb_Document","rollbackCommandGroup");
  const beforeSource=await source();
  baselineSourceSha=await hash(canonicalSource(beforeSource));
  baselineStructuralSha=await structuralSourceHash(beforeSource);
  if(baselineSourceSha!==a.expected_source_sha256)
    return fail("rejected","PCB source changed since the accepted baseline");
  const before=await readFills();
  beforeInventory=before;
  if(before.outlines.length===0)return fail("rejected","The exact PCB has no native copper-pour outlines to rebuild");
  if(before.outlines.some(pour=>typeof pour.id!=="string"||!pour.id||!Number.isInteger(pour.layer)||typeof pour.net!=="string"))
    return fail("unsupported","Native copper-pour identity, layer or net is malformed");
  const group=await api.pcb_Document.beginCommandGroup(`PCB rebuild copper ${a.attempt_id}`);
  if(!group?.groupId)return fail("unavailable","EDA did not open a copper rebuild command group");
  groupId=group.groupId;
  const rebuilt=await api.pcb_PrimitivePour.rebuildAllCopperRegions();await guard();
  if(!Array.isArray(rebuilt)||rebuilt.length>100000)throw new Error("Copper rebuild result is invalid");
  const after=await readFills();
  if(JSON.stringify(before.outlines)!==JSON.stringify(after.outlines))throw new Error("Pour outlines, nets or layers changed during fill rebuild");
  const missing=[];
  for(const outline of after.outlines){
    const regions=after.regions.filter(region=>region.pour_id===outline.id);
    if(regions.length===0||regions.some(region=>region.fill_count===0||region.unknown_fill_count>0||region.filled_count!==region.fill_count))
      missing.push({pour_id:outline.id,layer:outline.layer,net:outline.net,region_count:regions.length,
        fill_count:regions.reduce((sum,region)=>sum+region.fill_count,0)});
  }
  for(const layer of after.planeLayers){
    const regions=after.regions.filter(region=>region.pour_id===null&&region.layer===layer);
    if(regions.length===0||regions.some(region=>region.fill_count===0||region.unknown_fill_count>0||region.filled_count!==region.fill_count))
      missing.push({pour_id:null,layer,net:null,region_count:regions.length,
        fill_count:regions.reduce((sum,region)=>sum+region.fill_count,0)});
  }
  if(missing.length)throw new Error(`Native copper rebuild returned incomplete fill for ${missing.length} pour outline(s)`);
  const afterSource=await source();
  if(await structuralSourceHash(afterSource)!==baselineStructuralSha)
    throw new Error("Non-pour PCB source records changed during copper rebuild");
  if(await api.pcb_Document.commitCommandGroup(groupId)!==true)throw new Error("Copper rebuild command group did not commit");
  groupCommitted=true;
  const final=await readFills();
  const finalSource=await source();
  const finalStructuralSha=await structuralSourceHash(finalSource);
  const finalSourceSha=await hash(canonicalSource(finalSource));
  if(finalStructuralSha!==baselineStructuralSha)
    throw new Error("Non-pour PCB source records changed after copper rebuild commit");
  return {ok:true,status:"completed",read_only:false,project_uuid:a.expected_project_uuid,pcb_uuid:a.pcb_uuid,
    baseline_source_sha256:a.expected_source_sha256,source_sha256_before:baselineSourceSha,source_sha256_after:finalSourceSha,
    non_pour_source_sha256_before:baselineStructuralSha,non_pour_source_sha256_after:finalStructuralSha,
    command_group_id:groupId,source_identity_stable:true,pour_outline_count:final.outlines.length,
    initial_pour_outline_count:before.outlines.length,initial_poured_region_count:before.regions.length,
    initial_plane_layers:before.planeLayers,
    rebuilt_pour_group_count:rebuilt.length,poured_region_count:final.regions.length,
    filled_region_count:final.regions.filter(region=>region.fill_count>0&&region.fill_count===region.filled_count).length,
    layers:[...new Set(final.regions.map(region=>region.layer))].sort((left,right)=>left-right),
    copper_rebuilt:true,ratlines_checked:false,drc_run:false};
}catch(error){
  let rollbackVerified=false;
  if(groupId&&!groupCommitted){
    try{
      const rolledBack=await api.pcb_Document.rollbackCommandGroup(groupId)===true;
      if(rolledBack){
        const restored=await source();
        await guard();
        rollbackVerified=baselineStructuralSha!==null&&await structuralSourceHash(restored)===baselineStructuralSha;
      }
    }
    catch(_){rollbackVerified=false;}
  }
  return fail(groupCommitted||!rollbackVerified?"recovery_required":"rejected",String(error?.message??error),
    {command_group_id:groupId,command_group_committed:groupCommitted,rollback_verified:rollbackVerified,
     baseline_source_sha256:a.expected_source_sha256??null,source_sha256_before:baselineSourceSha,
     non_pour_source_sha256_before:baselineStructuralSha,
     initial_pour_outline_count:beforeInventory?.outlines?.length??null,
     initial_poured_region_count:beforeInventory?.regions?.length??null,
     initial_plane_layers:beforeInventory?.planeLayers??null});
}
