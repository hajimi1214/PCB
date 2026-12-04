// Rebuild one exact copper-pour outline and verify its filled regions.
const a=__CLI__.args||{};
const api=typeof eda==="undefined"?null:eda;
const fail=(status,reason,extra={})=>({ok:false,status,read_only:false,reason,...extra});
const has=(group,method)=>typeof api?.[group]?.[method]==="function";
const need=(group,method)=>{if(!has(group,method))throw new Error(`${group}.${method} is absent`);};
const guard=async()=>{
  need("dmt_Project","getCurrentProjectInfo");need("dmt_SelectControl","getCurrentDocumentInfo");need("dmt_Board","getAllBoardsInfo");
  const project=await api.dmt_Project.getCurrentProjectInfo();
  const document=await api.dmt_SelectControl.getCurrentDocumentInfo();
  const boards=await api.dmt_Board.getAllBoardsInfo();
  if(project?.uuid!==a.expected_project_uuid||document?.uuid!==a.pcb_uuid||document?.documentType!==3||
      document?.parentProjectUuid!==project.uuid||!Array.isArray(boards)||
      boards.filter(board=>board?.parentProjectUuid===project.uuid&&board?.pcb?.uuid===a.pcb_uuid).length!==1)
    throw new Error("Project, Board or focused PCB identity changed");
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
const sha=async text=>{
  const value=await globalThis.crypto.subtle.digest("SHA-256",new TextEncoder().encode(text));
  return Array.from(new Uint8Array(value),byte=>byte.toString(16).padStart(2,"0")).join("");
};
const nonPourSha=async text=>sha(canonicalSource(text).split("\n").filter(line=>{
  const split=line.indexOf("||");
  if(split<0)return true;
  try{return JSON.parse(line.slice(0,split)).type!=="POURED";}
  catch(_){return true;}
}).join("\n"));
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
  if(header?.uuid!==a.pcb_uuid)throw new Error("PCB DOCHEAD UUID differs from the target");
  delete header.updateTime;delete header.client;delete header.version;
  const newline=text.indexOf("\n");
  return `${JSON.stringify(stableJson(JSON.parse(first.slice(0,split))))}||${JSON.stringify(stableJson(header))}|\n${newline<0?"":text.slice(newline+1)}`;
};
const targetPour=async()=>{
  await guard();need("pcb_PrimitivePour","getAll");
  const pours=await api.pcb_PrimitivePour.getAll();await guard();
  if(!Array.isArray(pours)||pours.length>10000)throw new Error("Copper-pour outline inventory is invalid");
  const matches=pours.filter(pour=>pour?.getState_PrimitiveId?.()===a.pour_id);
  if(matches.length!==1)throw new Error("Exact pour outline ID is absent or ambiguous");
  const pour=matches[0];
  if(typeof pour.rebuildCopperRegion!=="function"||typeof pour.getCopperRegion!=="function")
    throw new Error("This native pour does not expose instance rebuild and fill-readback methods");
  const state={id:pour.getState_PrimitiveId(),layer:pour.getState_Layer(),net:pour.getState_Net()};
  if(state.layer!==a.expected_layer||state.net!==a.expected_net)throw new Error("Pour outline layer/net differs from the registered target");
  return {pour,state};
};
const fillState=async(pour,required)=>{
  const region=await pour.getCopperRegion();await guard();
  if(!region&&!required)return null;
  if(!region||typeof region.getState_PourPrimitiveId!=="function"||typeof region.getState_PourFills!=="function")
    throw new Error("Rebuilt Poured region is absent or unreadable");
  const pouredLayer=typeof region.getState_Layer==="function"?region.getState_Layer():a.expected_layer;
  if(region.getState_PourPrimitiveId()!==a.pour_id||pouredLayer!==a.expected_layer)
    throw new Error("Rebuilt Poured region is associated with another outline or copper layer");
  const fills=region.getState_PourFills();
  if(!Array.isArray(fills)||!fills.length)throw new Error("Rebuilt Poured region contains no fill areas");
  const filled=fills.filter(item=>item?.fill===true).length;
  const unknown=fills.filter(item=>item?.fill!==true&&item?.fill!==false).length;
  if(filled!==fills.length||unknown)throw new Error("One or more rebuilt fill areas are not reported filled");
  return {poured_id:typeof region.getState_PrimitiveId==="function"?region.getState_PrimitiveId():null,
    pour_id:a.pour_id,layer:pouredLayer,layer_source:typeof region.getState_Layer==="function"?"native_poured_getter":"verified_parent_pour",
    fill_count:fills.length,filled_count:filled};
};

let groupId=null,groupCommitted=false,baselineNonPourSha=null,sourceShaBefore=null;
try{
  if(typeof a.pcb_uuid!=="string"||!a.pcb_uuid||typeof a.expected_project_uuid!=="string"||!a.expected_project_uuid||
      typeof a.pour_id!=="string"||!a.pour_id||!Number.isInteger(a.expected_layer)||typeof a.expected_net!=="string"||
      !/^[0-9a-f]{64}$/.test(a.expected_non_pour_sha256||"")||!/^[0-9a-f]{64}$/.test(a.expected_source_sha256||"")||
      !/^[0-9a-f]{32}$/.test(a.attempt_id||""))
    return fail("rejected","Exact project/PCB/pour identity, source digests and local attempt ID are required");
  for(const [group,method] of [["pcb_Document","beginCommandGroup"],["pcb_Document","commitCommandGroup"],
      ["pcb_Document","rollbackCommandGroup"]])need(group,method);
  const beforeSource=await source();
  sourceShaBefore=await sha(canonicalSource(beforeSource));baselineNonPourSha=await nonPourSha(beforeSource);
  if(sourceShaBefore!==a.expected_source_sha256||baselineNonPourSha!==a.expected_non_pour_sha256)
    return fail("rejected","PCB source changed since the copper-rebuild run baseline");
  const before=await targetPour();
  const beforeFill=await fillState(before.pour,false);
  const group=await api.pcb_Document.beginCommandGroup(`PCB pour ${a.attempt_id}`);
  if(!group?.groupId)return fail("unavailable","EDA did not open a command group for the exact pour");
  groupId=group.groupId;
  const rebuilt=await before.pour.rebuildCopperRegion();await guard();
  if(!rebuilt)throw new Error("Native per-pour rebuild returned no Poured result");
  const after=await targetPour();
  if(JSON.stringify(before.state)!==JSON.stringify(after.state))throw new Error("Pour outline identity/net/layer changed during rebuild");
  const afterFill=await fillState(after.pour);
  const afterSource=await source();
  const nonPourAfter=await nonPourSha(afterSource);
  if(nonPourAfter!==baselineNonPourSha)throw new Error("A non-pour source record changed during rebuild");
  if(await api.pcb_Document.commitCommandGroup(groupId)!==true)throw new Error("Per-pour rebuild command group did not commit");
  groupCommitted=true;
  const finalSource=await source();
  const finalNonPour=await nonPourSha(finalSource);
  if(finalNonPour!==baselineNonPourSha)throw new Error("A non-pour source record changed after rebuild commit");
  return {ok:true,status:"completed",project_uuid:a.expected_project_uuid,pcb_uuid:a.pcb_uuid,pour_id:a.pour_id,
    expected_layer:a.expected_layer,expected_net:a.expected_net,attempt_id:a.attempt_id,command_group_id:groupId,
    baseline_source_sha256:a.expected_source_sha256,source_sha256_before:sourceShaBefore,
    source_sha256_after:await sha(canonicalSource(finalSource)),expected_non_pour_sha256:a.expected_non_pour_sha256,
    non_pour_source_sha256_after:finalNonPour,source_identity_stable:true,copper_rebuilt:true,
    fill_before:beforeFill,fill_after:afterFill};
}catch(error){
  let rollbackVerified=false;
  if(groupId&&!groupCommitted){
    try{
      const rolledBack=await api.pcb_Document.rollbackCommandGroup(groupId)===true;
      if(rolledBack){const restored=await source();await guard();rollbackVerified=await nonPourSha(restored)===baselineNonPourSha;}
    }catch(_){rollbackVerified=false;}
  }
  return fail(groupCommitted||!rollbackVerified?"recovery_required":"rejected",String(error?.message??error),
    {project_uuid:a.expected_project_uuid,pcb_uuid:a.pcb_uuid,pour_id:a.pour_id,expected_layer:a.expected_layer,
     expected_net:a.expected_net,attempt_id:a.attempt_id,command_group_id:groupId,command_group_committed:groupCommitted,
     source_sha256_before:sourceShaBefore,non_pour_source_sha256_before:baselineNonPourSha,
     rollback_verified:rollbackVerified});
}
