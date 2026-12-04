// Capture exact schematic symbol pins and explicit No-Connect attributes from one page.
const a=__CLI__.args||{};
const api=typeof eda==="undefined"?null:eda;
const fail=(status,reason,extra={})=>({ok:false,status,reason,...extra});
const has=(group,method)=>typeof api?.[group]?.[method]==="function";
const read=(object,name)=>{
  if(typeof object?.[name]!=="function")throw new Error(`UNSUPPORTED_GETTER:${name}`);
  return object[name]();
};
for(const [group,method] of [["dmt_Project","getCurrentProjectInfo"],["dmt_SelectControl","getCurrentDocumentInfo"],
  ["dmt_Board","getAllBoardsInfo"],["sch_PrimitiveComponent","getAll"],["sys_FileManager","getDocumentSource"]])
  if(!has(group,method))return fail("unsupported",`${group}.${method} is absent`);
if(typeof a.expected_project_uuid!=="string"||!a.expected_project_uuid||
    typeof a.expected_document_uuid!=="string"||!a.expected_document_uuid||
    typeof a.pcb_uuid!=="string"||!a.pcb_uuid||typeof a.schematic_uuid!=="string"||!a.schematic_uuid||
    typeof a.page_uuid!=="string"||!a.page_uuid||typeof a.board_name!=="string"||!a.board_name||
    typeof a.artifact_path!=="string"||!a.artifact_path||a.artifact_path.length>512||!has("sys_FileSystem","saveFileToFileSystem"))
  return fail("rejected","Exact project, Board, PCB, schematic and page UUIDs are required");
const project=await api.dmt_Project.getCurrentProjectInfo();
const current=await api.dmt_SelectControl.getCurrentDocumentInfo();
if(project?.uuid!==a.expected_project_uuid||current?.uuid!==a.expected_document_uuid||
    current?.parentProjectUuid!==project.uuid||current?.documentType!==1)
  return fail("target_mismatch","The requested schematic page is not focused in the expected project");
const boards=await api.dmt_Board.getAllBoardsInfo();
if(!Array.isArray(boards)||boards.length>64)return fail("unsupported","Board inventory is invalid or exceeds the limit");
const matches=boards.filter(board=>board?.parentProjectUuid===project.uuid&&board?.name===a.board_name&&
  board?.pcb?.uuid===a.pcb_uuid&&board?.schematic?.uuid===a.schematic_uuid&&
  (board.schematic.page||[]).some(page=>page.uuid===a.page_uuid));
if(matches.length!==1)return fail("target_mismatch","The exact page is not uniquely associated with the requested Board/PCB");
const source=await api.sys_FileManager.getDocumentSource();
if(typeof source!=="string")return fail("unsupported","Schematic document source is unavailable");
const digest=async text=>{
  if(!globalThis.crypto?.subtle)throw new Error("SHA-256 is unavailable");
  const result=await globalThis.crypto.subtle.digest("SHA-256",new TextEncoder().encode(text));
  return Array.from(new Uint8Array(result),byte=>byte.toString(16).padStart(2,"0")).join("");
};
const stableSource=source=>{
  if(typeof source!=="string"||new TextEncoder().encode(source).length>8*1024*1024)
    throw new Error("Schematic source is absent or exceeds 8 MiB");
  const newline=source.indexOf("\n"),lineEnd=newline<0?source.length:newline;
  const head=source.slice(0,lineEnd).replace(/\r$/,"");
  const split=head.indexOf("||");
  if(split<0)throw new Error("Schematic source DOCHEAD delimiter is missing");
  let shell,body;
  try{shell=JSON.parse(head.slice(0,split));body=JSON.parse(head.slice(split+2).replace(/\|$/,""));}
  catch(_){throw new Error("Schematic source DOCHEAD is malformed");}
  if(shell?.type!=="DOCHEAD"||body?.uuid!==a.page_uuid)throw new Error("Schematic source DOCHEAD target identity differs");
  delete body.client;delete body.updateTime;delete body.version;
  const tail=newline<0?"":source.slice(newline);
  return JSON.stringify(shell)+"||"+JSON.stringify(body)+"|"+tail;
};
try{
  const stableBefore=stableSource(source);
  const components=await api.sch_PrimitiveComponent.getAll();
  if(!Array.isArray(components)||components.length>2000)return fail("unsupported","Schematic component inventory is invalid or exceeds the limit");
  const pins=[];
  for(const component of components){
    if(typeof component.getAllPins!=="function")return fail("unsupported","Schematic component pin reader is absent");
    const componentId=read(component,"getState_PrimitiveId");
    const designator=read(component,"getState_Designator")??null;
    const uniqueId=read(component,"getState_UniqueId")??null;
    const physical=await component.getAllPins();
    if(!Array.isArray(physical)||pins.length+physical.length>100000)return fail("unsupported","Schematic pin inventory is invalid or exceeds the limit");
    for(const pin of physical)pins.push({component_id:componentId,designator,unique_id:uniqueId,
      primitive_id:read(pin,"getState_PrimitiveId"),number:read(pin,"getState_PinNumber"),
      name:read(pin,"getState_PinName"),no_connected:read(pin,"getState_NoConnected")??null});
  }
  const after=await api.sys_FileManager.getDocumentSource();
  const stableAfter=stableSource(after);
  const focus=await api.dmt_SelectControl.getCurrentDocumentInfo();
  const projectAfter=await api.dmt_Project.getCurrentProjectInfo();
  if(stableAfter!==stableBefore||focus?.uuid!==a.page_uuid||projectAfter?.uuid!==project.uuid)
  {
    const sourceChanged=stableAfter!==stableBefore;
    return fail("target_mismatch","Schematic source or focus changed during pin capture",{diagnostic:{
      source_changed:sourceChanged,source_before_sha256:await digest(stableBefore),
      source_after_sha256:await digest(stableAfter),
      focused_document_uuid:focus?.uuid??null,focused_document_type:focus?.documentType??null,
      project_after_uuid:projectAfter?.uuid??null}});
  }
  const snapshot={format:"JLCEDA schematic pin snapshot v1",project_uuid:project.uuid,board_name:a.board_name,
    pcb_uuid:a.pcb_uuid,schematic_uuid:a.schematic_uuid,page_uuid:a.page_uuid,
    source_document_sha256:await digest(stableBefore),editor_version:has("sys_Environment","getEditorCurrentVersion")?
      api.sys_Environment.getEditorCurrentVersion():null,captured_at_utc:new Date().toISOString(),
    components:components.length,pin_count:pins.length,pins};
  const serialized=JSON.stringify(snapshot);
  const bytes=new TextEncoder().encode(serialized);
  if(bytes.byteLength>8*1024*1024)return fail("rejected","Schematic pin snapshot exceeds the local artifact limit");
  const sha256=await digest(serialized);
  const saved=await api.sys_FileSystem.saveFileToFileSystem(a.artifact_path,
    new Blob([serialized],{type:"application/json"}));
  if(saved!==true)return fail("rejected","Schematic pin snapshot save was not confirmed");
  return {ok:true,status:"observed",read_only:true,project_uuid:project.uuid,board_name:a.board_name,
    pcb_uuid:a.pcb_uuid,schematic_uuid:a.schematic_uuid,page_uuid:a.page_uuid,
    source_document_sha256:snapshot.source_document_sha256,editor_version:snapshot.editor_version,
    component_count:components.length,pin_count:pins.length,artifact:{path:a.artifact_path,bytes:bytes.byteLength,sha256}};
}catch(error){return fail("unsupported","Schematic component/pin response does not match the verified getter contract",
  {diagnostic:{name:error?.name??null,message:String(error?.message??error).slice(0,240)}});}
