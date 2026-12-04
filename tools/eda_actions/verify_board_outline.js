// Verify one exact source-bound board outline in a focused native PCB.
const a=__CLI__.args||{};
const api=typeof eda==="undefined"?null:eda;
const fail=(status,reason,extra={})=>({ok:false,status,read_only:true,reason,...extra});
const has=(group,method)=>typeof api?.[group]?.[method]==="function";
const uuid=value=>typeof value==="string"&&/^[0-9a-f]{8,64}$/i.test(value);
const finite=value=>typeof value==="number"&&Number.isFinite(value)&&Math.abs(value)<=1000000;
const close=(left,right,tolerance=0.15)=>finite(left)&&finite(right)&&Math.abs(left-right)<=tolerance;
const state=(object,key)=>{
  const getter=object?.[`getState_${key}`];
  return typeof getter==="function"?getter.call(object):undefined;
};
const stableSource=(text,pcbUuid)=>{
  if(typeof text!=="string"||text.length===0)throw new Error("Native PCB source is unavailable");
  const newline=text.indexOf("\n"),lineEnd=newline<0?text.length:newline;
  const rawHead=text.slice(0,lineEnd).replace(/\r$/g,"");
  const tail=newline<0?"":text.slice(newline);
  const split=rawHead.indexOf("||");
  if(split<0)throw new Error("Native PCB source header is malformed");
  const shell=JSON.parse(rawHead.slice(0,split));
  const body=JSON.parse(rawHead.slice(split+2).replace(/\|$/g,""));
  if(shell?.type!=="DOCHEAD"||body?.uuid!==pcbUuid)throw new Error("Native PCB source identity differs");
  delete body.updateTime;delete body.client;delete body.version;
  return `${JSON.stringify(shell)}||${JSON.stringify(body)}|${tail}`;
};
for(const [group,method] of [["dmt_Project","getCurrentProjectInfo"],
  ["dmt_SelectControl","getCurrentDocumentInfo"],["dmt_Board","getAllBoardsInfo"],
  ["sys_FileManager","getDocumentSource"],["pcb_PrimitivePolyline","getAll"],
  ["pcb_Layer","getAllLayers"]])
  if(!has(group,method))return fail("unsupported",`${group}.${method} is absent`);
if(!uuid(a.expected_project_uuid)||!uuid(a.expected_document_uuid)||a.expected_document_uuid!==a.pcb_uuid||
   !uuid(a.pcb_uuid)||!uuid(a.outline_primitive_id)||!Array.isArray(a.outline_points_mil)||
   a.outline_points_mil.length<5||a.outline_points_mil.length>64||
   a.outline_points_mil.some(point=>!Array.isArray(point)||point.length!==2||!point.every(finite))||
   !finite(a.outline_width_mil)||a.outline_width_mil<0.1||a.outline_width_mil>10)
  return fail("rejected","Exact project/PCB identity and bounded source-outline geometry are required");
const expected=a.outline_points_mil;
if(expected[0][0]!==expected.at(-1)[0]||expected[0][1]!==expected.at(-1)[1])
  return fail("rejected","Expected board outline must explicitly close at its first vertex");
const project=await api.dmt_Project.getCurrentProjectInfo();
const focus=await api.dmt_SelectControl.getCurrentDocumentInfo();
if(project?.uuid!==a.expected_project_uuid||focus?.uuid!==a.pcb_uuid||
   focus?.parentProjectUuid!==project.uuid||focus?.documentType!==3)
  return fail("target_mismatch","The exact target PCB must be focused before outline verification");
const boards=await api.dmt_Board.getAllBoardsInfo();
if(!Array.isArray(boards)||boards.length>64||
   boards.filter(board=>board?.parentProjectUuid===project.uuid&&board?.pcb?.uuid===a.pcb_uuid).length!==1)
  return fail("target_mismatch","The target PCB is not uniquely associated with a Board");
let sourceBefore;
try{sourceBefore=stableSource(await api.sys_FileManager.getDocumentSource(),a.pcb_uuid);}
catch(_){return fail("unsupported","Native PCB source is unavailable or malformed");}
const polylines=await api.pcb_PrimitivePolyline.getAll();
if(!Array.isArray(polylines)||polylines.length>50000)
  return fail("unsupported","Native polyline inventory is invalid");
const outlines=polylines.filter(item=>state(item,"Layer")===11);
if(outlines.length!==1)
  return fail("comparison_failed","Target PCB must contain exactly one board outline",{outline_count:outlines.length});
const outline=outlines[0];
const primitiveId=state(outline,"PrimitiveId");
const lineWidth=state(outline,"LineWidth");
const polygon=state(outline,"Polygon");
const source=polygon&&typeof polygon.getSource==="function"?polygon.getSource():
  Array.isArray(polygon)?polygon:null;
if(primitiveId!==a.outline_primitive_id||!finite(lineWidth)||!close(lineWidth,a.outline_width_mil,1e-6)||
   !Array.isArray(source)||source.length<9||source[2]!=="L"||(source.length-3)%2!==0)
  return fail("comparison_failed","Native outline identity, width or polygon encoding differs");
const actual=[[source[0],source[1]],...Array.from({length:(source.length-3)/2},(_,index)=>
  [source[3+index*2],source[4+index*2]])];
if(actual.some(point=>!point.every(finite)))
  return fail("unsupported","Native outline contains a malformed vertex");
if(actual[0][0]!==actual.at(-1)[0]||actual[0][1]!==actual.at(-1)[1])
  return fail("comparison_failed","Native outline must be explicitly closed at its first vertex");
actual.pop();
const expectedOpen=expected.slice(0,-1);
let match=null;
if(actual.length===expectedOpen.length){
  for(let offset=0;offset<actual.length&&!match;offset++){
    for(const direction of [1,-1]){
      const paired=expectedOpen.map((_,index)=>actual[(offset+direction*index+actual.length)%actual.length]);
      if(paired.every((point,index)=>close(point[0],expectedOpen[index][0])&&close(point[1],expectedOpen[index][1]))){
        match={offset,direction,points:paired};break;
      }
    }
  }
}
if(!match)return fail("comparison_failed","Native outline vertices differ from the exact expected geometry",
  {expected_vertex_count:expectedOpen.length,actual_vertex_count:actual.length});
const layers=await api.pcb_Layer.getAllLayers();
if(!Array.isArray(layers)||layers.length>4096)
  return fail("unsupported","Copper-layer inventory is invalid");
const enabledSignalLayerIds=layers.filter(layer=>layer?.type==="SIGNAL"&&layer.layerStatus!==0)
  .map(layer=>layer.id).sort((left,right)=>left-right);
if(enabledSignalLayerIds.some(id=>!Number.isInteger(id))||new Set(enabledSignalLayerIds).size!==enabledSignalLayerIds.length)
  return fail("unsupported","Enabled SIGNAL layer IDs are malformed");
const projectAfter=await api.dmt_Project.getCurrentProjectInfo();
const focusAfter=await api.dmt_SelectControl.getCurrentDocumentInfo();
let sourceAfter;
try{sourceAfter=stableSource(await api.sys_FileManager.getDocumentSource(),a.pcb_uuid);}
catch(_){return fail("unsupported","Native PCB source changed to an unsupported format");}
if(projectAfter?.uuid!==project.uuid||focusAfter?.uuid!==a.pcb_uuid||
   focusAfter?.parentProjectUuid!==project.uuid||focusAfter?.documentType!==3||sourceAfter!==sourceBefore)
  return fail("target_mismatch","Project, PCB focus or native source changed during outline verification");
const sourceDigest=await globalThis.crypto.subtle.digest("SHA-256",new TextEncoder().encode(sourceBefore));
const sourceSha256=Array.from(new Uint8Array(sourceDigest),value=>value.toString(16).padStart(2,"0")).join("");
return {ok:true,status:"observed",read_only:true,project_uuid:project.uuid,pcb_uuid:a.pcb_uuid,
  outline_primitive_id:primitiveId,outline_layer:11,outline_width_mil:lineWidth,
  outline_polygon_source:source,outline_matches_expected:true,vertex_match:{offset:match.offset,direction:match.direction},
  enabled_signal_layer_ids:enabledSignalLayerIds,source_document_sha256:sourceSha256,
  limitation:"This proves exact board-outline persistence and native coordinate readback on this PCB. It does not calibrate arbitrary component-rotation handedness or establish remaining assembly/electrical/manufacturing constraints."};
