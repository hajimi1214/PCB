// Capture every native PCB component and physical pad for independent comparison.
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
  ["sys_FileSystem","saveFileToFileSystem"],["pcb_PrimitiveComponent","getAll"],["pcb_PrimitivePad","getAll"]])
  if(!has(group,method))return fail("unsupported",`${group}.${method} is absent`);
if(typeof a.expected_project_uuid!=="string"||!a.expected_project_uuid||
    typeof a.expected_document_uuid!=="string"||a.expected_document_uuid!==a.pcb_uuid||
    typeof a.pcb_uuid!=="string"||!a.pcb_uuid||typeof a.artifact_path!=="string"||!a.artifact_path||a.artifact_path.length>512)
  return fail("rejected","Exact project, focused PCB, and managed artifact path are required");
const project=await api.dmt_Project.getCurrentProjectInfo();
const current=await api.dmt_SelectControl.getCurrentDocumentInfo();
if(project?.uuid!==a.expected_project_uuid||current?.uuid!==a.pcb_uuid||
    current?.parentProjectUuid!==project.uuid||current?.documentType!==3)
  return fail("target_mismatch","The requested PCB is not the focused document in the expected project");
const boards=await api.dmt_Board.getAllBoardsInfo();
if(!Array.isArray(boards)||boards.length>64)return fail("unsupported","Board inventory is invalid or exceeds the limit");
const matches=boards.filter(board=>board?.parentProjectUuid===project.uuid&&board?.pcb?.uuid===a.pcb_uuid);
if(matches.length!==1)return fail("target_mismatch","PCB is not uniquely associated with a Board in the selected project");
const readSource=async()=>{
  const source=await api.sys_FileManager.getDocumentSource();
  if(typeof source!=="string")throw new Error("PCB source is unavailable");
  const newline=source.indexOf("\n"),head=source.slice(0,newline<0?source.length:newline).replace(/\r$/,"");
  const split=head.indexOf("||");
  if(split<0)throw new Error("PCB source header is malformed");
  const shell=JSON.parse(head.slice(0,split));
  const body=JSON.parse(head.slice(split+2).replace(/\|$/,""));
  if(shell?.type!=="DOCHEAD"||body?.uuid!==a.pcb_uuid)throw new Error("PCB source header identity differs");
  delete body.updateTime;delete body.client;delete body.version;
  const tail=newline<0?"":source.slice(newline);
  return JSON.stringify(shell)+"||"+JSON.stringify(body)+"|"+tail;
};
const digest=async text=>{
  if(!globalThis.crypto?.subtle)throw new Error("SHA-256 is unavailable");
  const bytes=new TextEncoder().encode(text);
  const value=await globalThis.crypto.subtle.digest("SHA-256",bytes);
  return {bytes:bytes.byteLength,sha256:Array.from(new Uint8Array(value),b=>b.toString(16).padStart(2,"0")).join("")};
};
try{
  const sourceBefore=await readSource();
  const components=await api.pcb_PrimitiveComponent.getAll();
  if(!Array.isArray(components)||components.length>1000)return fail("unsupported","PCB component inventory is invalid or exceeds the limit");
  components.sort((left,right)=>String(read(left,"getState_PrimitiveId")).localeCompare(String(read(right,"getState_PrimitiveId"))));
  const rows=[],pads=[];
  for(const component of components){
    const componentId=read(component,"getState_PrimitiveId");
    if(typeof component.getAllPins!=="function")return fail("unsupported","PCB component physical-pad read is absent");
    const physical=await component.getAllPins();
    if(!Array.isArray(physical)||pads.length+physical.length>100000)return fail("unsupported","Physical-pad inventory is invalid or exceeds the limit");
    rows.push({primitive_id:componentId,designator:read(component,"getState_Designator")??null,
      unique_id:read(component,"getState_UniqueId")??null,
      device:read(component,"getState_Component")??null,footprint:read(component,"getState_Footprint")??null,
      physical_pad_count:physical.length});
    for(const pad of physical) pads.push({component_id:componentId,
      parent_component_id:read(pad,"getState_ParentComponentPrimitiveId"),
      primitive_id:read(pad,"getState_PrimitiveId"),pad_number:read(pad,"getState_PadNumber"),
      net:read(pad,"getState_Net")??null,pad_type:read(pad,"getState_PadType"),
      pad_shape:read(pad,"getState_Pad")??null,hole:read(pad,"getState_Hole"),
      metallization:read(pad,"getState_Metallization"),special_pad:read(pad,"getState_SpecialPad")??null});
  }
  const componentIds=new Set(rows.map(component=>component.primitive_id));
  const knownPadIds=new Set(pads.map(pad=>pad.primitive_id));
  const standalone=await api.pcb_PrimitivePad.getAll();
  if(!Array.isArray(standalone)||standalone.length+pads.length>100000)
    return fail("unsupported","Standalone PCB pad inventory is invalid or exceeds the local limit");
  for(const pad of standalone){
    const primitiveId=read(pad,"getState_PrimitiveId");
    if(knownPadIds.has(primitiveId))continue;
    const parent=typeof pad?.getState_ParentComponentPrimitiveId==="function"?
      read(pad,"getState_ParentComponentPrimitiveId")??null:null;
    if(parent&&componentIds.has(parent))continue;
    if(parent)return fail("unsupported","PCB pad references an unobserved component parent",{primitive_id:primitiveId,parent_component_id:parent});
    pads.push({component_id:null,parent_component_id:null,primitive_id:primitiveId,
      pad_number:read(pad,"getState_PadNumber"),net:read(pad,"getState_Net")??null,
      pad_type:read(pad,"getState_PadType"),pad_shape:read(pad,"getState_Pad")??null,
      hole:read(pad,"getState_Hole"),metallization:read(pad,"getState_Metallization"),
      special_pad:read(pad,"getState_SpecialPad")??null});
  }
  pads.sort((left,right)=>`${left.component_id}/${left.primitive_id}`.localeCompare(`${right.component_id}/${right.primitive_id}`));
  const sourceAfter=await readSource();
  const focusAfter=await api.dmt_SelectControl.getCurrentDocumentInfo();
  if(sourceAfter!==sourceBefore||focusAfter?.uuid!==a.pcb_uuid||
      (await api.dmt_Project.getCurrentProjectInfo())?.uuid!==a.expected_project_uuid)
    return fail("target_mismatch","PCB source, project, or focus changed during the physical-pad snapshot");
  const snapshot={format:"JLCEDA live PCB component-pad snapshot v1",project_uuid:project.uuid,
    pcb_uuid:a.pcb_uuid,board_name:matches[0].name,schematic_uuid:matches[0].schematic?.uuid??null,
    editor_version:has("sys_Environment","getEditorCurrentVersion")?api.sys_Environment.getEditorCurrentVersion():null,
    captured_at_utc:new Date().toISOString(),source_document_sha256:(await digest(sourceBefore)).sha256,
    components:rows,pads};
  const serialized=JSON.stringify(snapshot);
  const info=await digest(serialized);
  if(info.bytes>8*1024*1024)return fail("rejected","Physical-pad snapshot exceeds the local artifact limit");
  const saved=await api.sys_FileSystem.saveFileToFileSystem(a.artifact_path,
    new Blob([serialized],{type:"application/json"}));
  if(saved!==true)return fail("rejected","Physical-pad snapshot save was not confirmed");
  return {ok:true,status:"observed",read_only:true,project_uuid:project.uuid,pcb_uuid:a.pcb_uuid,
    source_document_sha256:snapshot.source_document_sha256,component_count:rows.length,physical_pad_count:pads.length,
    artifact:{path:a.artifact_path,bytes:info.bytes,sha256:info.sha256},editor_version:snapshot.editor_version,
    limitation:"The snapshot preserves native device/footprint references and every physical pad instance; it does not verify copper geometry connectivity."};
}catch(error){return fail("unsupported","PCB component/pad snapshot does not match the verified getter contract",
  {diagnostic:{name:error?.name??null,message:String(error?.message??error).slice(0,240)}});}
