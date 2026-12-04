// Read every PCB component and physical pad, retaining repeated and standalone pad identities.
const a=__CLI__.args||{};
const api=typeof eda==="undefined"?null:eda;
const fail=(status,reason,extra={})=>({ok:false,status,reason,...extra});
const has=(group,method)=>typeof api?.[group]?.[method]==="function";
const read=(object,name)=>{
  if(typeof object?.[name]!=="function")throw new Error(`UNSUPPORTED_GETTER:${name}`);
  return object[name]();
};
for(const [group,method] of [["dmt_Project","getCurrentProjectInfo"],["dmt_SelectControl","getCurrentDocumentInfo"],
  ["dmt_Board","getAllBoardsInfo"],["sys_FileManager","getDocumentSource"],
  ["pcb_PrimitiveComponent","getAll"],["pcb_PrimitivePad","getAll"]])
  if(!has(group,method))return fail("unsupported",`${group}.${method} is absent`);
const validUuid=value=>typeof value==="string"&&/^[0-9a-f]{8,64}$/i.test(value);
if(!validUuid(a.expected_project_uuid)||!validUuid(a.expected_document_uuid)||
   a.expected_document_uuid!==a.pcb_uuid||!validUuid(a.pcb_uuid))
  return fail("rejected","Exact project and focused PCB identities are required");
const project=await api.dmt_Project.getCurrentProjectInfo();
const focused=await api.dmt_SelectControl.getCurrentDocumentInfo();
if(project?.uuid!==a.expected_project_uuid||focused?.uuid!==a.pcb_uuid||
   focused?.parentProjectUuid!==project.uuid||focused?.documentType!==3)
  return fail("target_mismatch","The exact target PCB must be focused in the expected project");
const boards=await api.dmt_Board.getAllBoardsInfo();
if(!Array.isArray(boards)||boards.length>64)return fail("unsupported","Board inventory is invalid or exceeds 64 entries");
const matches=boards.filter(board=>board?.parentProjectUuid===project.uuid&&board?.pcb?.uuid===a.pcb_uuid);
if(matches.length!==1||!matches[0].schematic?.uuid)
  return fail("target_mismatch","The PCB is not uniquely associated with a Board and schematic");
const stableSource=source=>{
  if(typeof source!=="string"||new TextEncoder().encode(source).length>32*1024*1024)
    throw new Error("PCB source is absent or exceeds 32 MiB");
  const newline=source.indexOf("\n"),head=source.slice(0,newline<0?source.length:newline).replace(/\r$/,""),split=head.indexOf("||");
  if(split<0)throw new Error("PCB DOCHEAD delimiter is missing");
  const shell=JSON.parse(head.slice(0,split)),body=JSON.parse(head.slice(split+2).replace(/\|$/,""));
  if(shell?.type!=="DOCHEAD"||body?.uuid!==a.pcb_uuid)throw new Error("PCB source UUID differs from focused target");
  delete body.client;delete body.updateTime;delete body.version;
  return `${JSON.stringify(shell)}||${JSON.stringify(body)}|${newline<0?"":source.slice(newline)}`;
};
const sourceBefore=stableSource(await api.sys_FileManager.getDocumentSource());
const components=await api.pcb_PrimitiveComponent.getAll();
if(!Array.isArray(components)||components.length>1000)
  return fail("unsupported","PCB component inventory is invalid or exceeds 1000 objects");
const componentRows=[],pads=[],componentIds=new Set(),padIds=new Set();
for(const component of components){
  const primitiveId=read(component,"getState_PrimitiveId");
  if(typeof primitiveId!=="string"||!primitiveId||componentIds.has(primitiveId))
    return fail("comparison_failed","PCB component primitive IDs are absent or duplicated");
  componentIds.add(primitiveId);
  if(typeof component.getAllPins!=="function")return fail("unsupported","PCB component physical-pad reader is absent");
  const physical=await component.getAllPins();
  if(!Array.isArray(physical)||pads.length+physical.length>100000)
    return fail("unsupported","PCB physical-pad inventory is invalid or exceeds 100000 objects");
  const componentRow={primitive_id:primitiveId,unique_id:read(component,"getState_UniqueId")??null,
    designator:read(component,"getState_Designator")??null,device:read(component,"getState_Component")??null,
    footprint:read(component,"getState_Footprint")??null,physical_pad_count:physical.length};
  componentRows.push(componentRow);
  for(const pad of physical)pads.push(readPad(pad,primitiveId));
}
for(const pad of pads){
  if(typeof pad.primitive_id!=="string"||!pad.primitive_id||padIds.has(pad.primitive_id))
    return fail("comparison_failed","PCB physical pad primitive IDs are absent or duplicated");
  padIds.add(pad.primitive_id);
}
const standalone=await api.pcb_PrimitivePad.getAll();
if(!Array.isArray(standalone)||standalone.length+pads.length>100000)
  return fail("unsupported","Global physical-pad inventory is invalid or exceeds 100000 objects");
for(const pad of standalone){
  const primitiveId=read(pad,"getState_PrimitiveId");
  if(padIds.has(primitiveId))continue;
  const parent=typeof pad.getState_ParentComponentPrimitiveId==="function"?
    read(pad,"getState_ParentComponentPrimitiveId")??null:null;
  if(parent&&componentIds.has(parent))continue;
  if(parent)return fail("unsupported","Global pad references a component absent from the component inventory",
    {primitive_id:primitiveId,parent_component_id:parent});
  const row=readPad(pad,null);
  if(typeof row.primitive_id!=="string"||!row.primitive_id||padIds.has(row.primitive_id))
    return fail("comparison_failed","Standalone physical pad primitive IDs are absent or duplicated");
  padIds.add(row.primitive_id);pads.push(row);
}
const focusAfter=await api.dmt_SelectControl.getCurrentDocumentInfo();
const projectAfter=await api.dmt_Project.getCurrentProjectInfo();
if(projectAfter?.uuid!==project.uuid||focusAfter?.uuid!==a.pcb_uuid||
   focusAfter?.parentProjectUuid!==project.uuid||focusAfter?.documentType!==3||
   stableSource(await api.sys_FileManager.getDocumentSource())!==sourceBefore)
  return fail("target_mismatch","Project, focus or PCB source changed during physical model capture");
if(typeof globalThis.crypto?.subtle?.digest!=="function")
  return fail("unsupported","SHA-256 is unavailable");
const sourceHash=await globalThis.crypto.subtle.digest("SHA-256",new TextEncoder().encode(sourceBefore));
const sourceSha256=Array.from(new Uint8Array(sourceHash),byte=>byte.toString(16).padStart(2,"0")).join("");
componentRows.sort((left,right)=>String(left.primitive_id).localeCompare(String(right.primitive_id)));
pads.sort((left,right)=>`${left.component_id??""}/${left.primitive_id}`.localeCompare(`${right.component_id??""}/${right.primitive_id}`));
const snapshot={format:"JLCEDA live PCB component-pad model v1",project_uuid:project.uuid,board_name:matches[0].name,
  pcb_uuid:a.pcb_uuid,schematic_uuid:matches[0].schematic.uuid,
  editor_version:has("sys_Environment","getEditorCurrentVersion")?api.sys_Environment.getEditorCurrentVersion():null,
  source_document_sha256:sourceSha256,components:componentRows,pads};
const serialized=JSON.stringify(snapshot),byteLength=new TextEncoder().encode(serialized).byteLength;
if(byteLength>6*1024*1024)return fail("rejected","Live PCB model exceeds the 6 MiB CLI output budget",{byte_length:byteLength});
return {ok:true,status:"observed",read_only:true,project_uuid:project.uuid,pcb_uuid:a.pcb_uuid,
  board_name:matches[0].name,schematic_uuid:matches[0].schematic.uuid,editor_version:snapshot.editor_version,
  source_document_sha256:sourceSha256,component_count:componentRows.length,physical_pad_count:pads.length,
  standalone_pad_count:pads.filter(pad=>pad.component_id===null).length,
  snapshot_sha256:await digest(serialized),snapshot_bytes:byteLength,snapshot,
  limitation:"Every physical pad instance is retained, including duplicate-number pads and standalone mechanical pads. This does not prove copper geometry connectivity."};
async function digest(value){
  const result=await globalThis.crypto.subtle.digest("SHA-256",new TextEncoder().encode(value));
  return Array.from(new Uint8Array(result),byte=>byte.toString(16).padStart(2,"0")).join("");
}
function readPad(pad,componentId){
  return {component_id:componentId,parent_component_id:typeof pad.getState_ParentComponentPrimitiveId==="function"?
      read(pad,"getState_ParentComponentPrimitiveId")??null:null,
    primitive_id:read(pad,"getState_PrimitiveId"),pad_number:read(pad,"getState_PadNumber"),
    net:read(pad,"getState_Net")??null,pad_type:read(pad,"getState_PadType"),
    pad_shape:read(pad,"getState_Pad")??null,hole:read(pad,"getState_Hole"),
    metallization:read(pad,"getState_Metallization"),special_pad:read(pad,"getState_SpecialPad")??null,
    x:typeof pad.getState_X==="function"?read(pad,"getState_X"):null,
    y:typeof pad.getState_Y==="function"?read(pad,"getState_Y"):null,
    layer:typeof pad.getState_Layer==="function"?read(pad,"getState_Layer"):null};
}
