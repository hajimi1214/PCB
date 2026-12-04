// Read every schematic pin and its explicit No-Connect flag on one exact Board page.
const a=__CLI__.args||{};
const api=typeof eda==="undefined"?null:eda;
const fail=(status,reason,extra={})=>({ok:false,status,reason,...extra});
const has=(group,method)=>typeof api?.[group]?.[method]==="function";
const read=(object,name)=>{
  if(typeof object?.[name]!=="function")throw new Error(`UNSUPPORTED_GETTER:${name}`);
  return object[name]();
};
const readOptional=(object,name)=>{
  if(typeof object?.[name]!=="function")return null;
  try{return object[name]();}catch(_){return null;}
};
const libraryIdentity=value=>{
  if(typeof value==="string")return {uuid:value,library_uuid:null};
  if(!value||typeof value!=="object")return {uuid:null,library_uuid:null};
  return {uuid:typeof value.uuid==="string"?value.uuid:null,
    library_uuid:typeof value.libraryUuid==="string"?value.libraryUuid:null};
};
for(const [group,method] of [["dmt_Project","getCurrentProjectInfo"],["dmt_SelectControl","getCurrentDocumentInfo"],
  ["dmt_Board","getAllBoardsInfo"],["sys_FileManager","getDocumentSource"],["sch_PrimitiveComponent","getAll"]])
  if(!has(group,method))return fail("unsupported",`${group}.${method} is absent`);
const uuid=value=>typeof value==="string"&&/^[0-9a-f]{8,64}$/i.test(value);
if(!uuid(a.expected_project_uuid)||!uuid(a.expected_document_uuid)||!uuid(a.pcb_uuid)||
   !uuid(a.schematic_uuid)||!uuid(a.page_uuid)||a.expected_document_uuid!==a.page_uuid||
   typeof a.board_name!=="string"||!a.board_name)
  return fail("rejected","Exact project, Board, PCB, schematic and focused page identities are required");
const project=await api.dmt_Project.getCurrentProjectInfo();
const focused=await api.dmt_SelectControl.getCurrentDocumentInfo();
if(project?.uuid!==a.expected_project_uuid||focused?.uuid!==a.page_uuid||
   focused?.parentProjectUuid!==project.uuid||focused?.documentType!==1)
  return fail("target_mismatch","The exact schematic page must be focused in the expected project");
const boards=await api.dmt_Board.getAllBoardsInfo();
if(!Array.isArray(boards)||boards.length>64)return fail("unsupported","Board inventory is invalid or exceeds 64 entries");
const matches=boards.filter(board=>board?.parentProjectUuid===project.uuid&&board?.name===a.board_name&&
  board?.pcb?.uuid===a.pcb_uuid&&board?.schematic?.uuid===a.schematic_uuid&&
  (board.schematic.page||[]).some(page=>page?.uuid===a.page_uuid));
if(matches.length!==1)return fail("target_mismatch","The exact page is not uniquely associated with the requested Board");
const stableSource=source=>{
  if(typeof source!=="string"||new TextEncoder().encode(source).length>32*1024*1024)
    throw new Error("Schematic page source is absent or exceeds 32 MiB");
  const newline=source.indexOf("\n"),head=source.slice(0,newline<0?source.length:newline).replace(/\r$/,""),split=head.indexOf("||");
  if(split<0)throw new Error("Schematic page DOCHEAD delimiter is missing");
  const shell=JSON.parse(head.slice(0,split)),body=JSON.parse(head.slice(split+2).replace(/\|$/,""));
  if(shell?.type!=="DOCHEAD"||body?.uuid!==a.page_uuid)throw new Error("Schematic page source UUID differs from focused target");
  delete body.client;delete body.updateTime;delete body.version;
  return `${JSON.stringify(shell)}||${JSON.stringify(body)}|${newline<0?"":source.slice(newline)}`;
};
const sourceBefore=stableSource(await api.sys_FileManager.getDocumentSource());
const components=await api.sch_PrimitiveComponent.getAll();
if(!Array.isArray(components)||components.length>2000)
  return fail("unsupported","Schematic component inventory is invalid or exceeds 2000 objects");
const rows=[],componentBindings=[],componentIds=new Set(),pinIds=new Set();
for(const component of components){
  if(typeof component?.getAllPins!=="function")return fail("unsupported","Schematic component pin reader is absent");
  const componentId=read(component,"getState_PrimitiveId");
  if(typeof componentId!=="string"||!componentId||componentIds.has(componentId))
    return fail("comparison_failed","Schematic component primitive IDs are absent or duplicated");
  componentIds.add(componentId);
  const designator=read(component,"getState_Designator")??null;
  const uniqueId=read(component,"getState_UniqueId")??null;
  const device=libraryIdentity(readOptional(component,"getState_Component"));
  const symbol=libraryIdentity(readOptional(component,"getState_Symbol"));
  const footprint=libraryIdentity(readOptional(component,"getState_Footprint"));
  const otherProperty=readOptional(component,"getState_OtherProperty");
  componentBindings.push({component_id:componentId,designator,unique_id:uniqueId,
    device_uuid:device.uuid,device_library_uuid:device.library_uuid,
    symbol_uuid:symbol.uuid,symbol_library_uuid:symbol.library_uuid,
    footprint_uuid:footprint.uuid,footprint_library_uuid:footprint.library_uuid,
    property_library_ids:{
      Device:typeof otherProperty?.Device==="string"?otherProperty.Device:null,
      Symbol:typeof otherProperty?.Symbol==="string"?otherProperty.Symbol:null,
      Footprint:typeof otherProperty?.Footprint==="string"?otherProperty.Footprint:null,
    }});
  const pins=await component.getAllPins();
  if(!Array.isArray(pins)||rows.length+pins.length>100000)
    return fail("unsupported","Schematic pin inventory is invalid or exceeds 100000 objects");
  for(const pin of pins){
    const primitiveId=read(pin,"getState_PrimitiveId");
    if(typeof primitiveId!=="string"||!primitiveId||pinIds.has(primitiveId))
      return fail("comparison_failed","Schematic pin primitive IDs are absent or duplicated");
    pinIds.add(primitiveId);
    const number=read(pin,"getState_PinNumber");
    if(typeof number!=="string"||!number)return fail("unsupported","Schematic pin number is absent");
    rows.push({component_id:componentId,unique_id:uniqueId,designator,primitive_id:primitiveId,
      number,name:read(pin,"getState_PinName")??null,no_connected:read(pin,"getState_NoConnected")??null});
  }
}
const finalFocus=await api.dmt_SelectControl.getCurrentDocumentInfo();
const finalProject=await api.dmt_Project.getCurrentProjectInfo();
if(finalProject?.uuid!==project.uuid||finalFocus?.uuid!==a.page_uuid||
   finalFocus?.parentProjectUuid!==project.uuid||finalFocus?.documentType!==1||
   stableSource(await api.sys_FileManager.getDocumentSource())!==sourceBefore)
  return fail("target_mismatch","Project, focus or schematic source changed during pin capture");
const sourceHash=await globalThis.crypto.subtle.digest("SHA-256",new TextEncoder().encode(sourceBefore));
const sourceSha256=Array.from(new Uint8Array(sourceHash),byte=>byte.toString(16).padStart(2,"0")).join("");
return {ok:true,status:"observed",read_only:true,project_uuid:project.uuid,board_name:a.board_name,
  pcb_uuid:a.pcb_uuid,schematic_uuid:a.schematic_uuid,page_uuid:a.page_uuid,
  editor_version:has("sys_Environment","getEditorCurrentVersion")?api.sys_Environment.getEditorCurrentVersion():null,
  source_document_sha256:sourceSha256,component_count:components.length,pin_count:rows.length,
  explicit_no_connect_count:rows.filter(pin=>pin.no_connected===true).length,
  component_bindings:componentBindings,pins:rows,
  limitation:"Page-local symbol pins and explicit No-Connect flags are read from native EDA objects. Component library bindings are observations only; native netlist remains the authority for connected nets."};
