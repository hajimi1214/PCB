// Read exact physical-pad semantics for a bounded set of exact PCB component references.
const a=__CLI__.args||{};
const api=typeof eda==="undefined"?null:eda;
const fail=(status,reason,extra={})=>({ok:false,status,reason,...extra});
const has=(group,method)=>typeof api?.[group]?.[method]==="function";
const read=(object,name)=>{
  if(typeof object?.[name]!=="function")throw new Error(`UNSUPPORTED_GETTER:${name}`);
  return object[name]();
};
for(const [group,method] of [["dmt_Project","getCurrentProjectInfo"],["dmt_SelectControl","getCurrentDocumentInfo"],
  ["dmt_Board","getAllBoardsInfo"],["sys_FileManager","getDocumentSource"],["pcb_PrimitiveComponent","getAll"]])
  if(!has(group,method))return fail("unsupported",`${group}.${method} is absent`);
const uuid=value=>typeof value==="string"&&/^[0-9a-f]{8,64}$/i.test(value);
if(!uuid(a.expected_project_uuid)||!uuid(a.expected_document_uuid)||a.expected_document_uuid!==a.pcb_uuid||!uuid(a.pcb_uuid)||
   !Array.isArray(a.designators)||a.designators.length<1||a.designators.length>16||
   a.designators.some(ref=>typeof ref!=="string"||!/^[A-Za-z][A-Za-z0-9_]*$/.test(ref))||
   new Set(a.designators).size!==a.designators.length)
  return fail("rejected","Exact project/PCB UUIDs and 1..16 unique literal component designators are required");
const project=await api.dmt_Project.getCurrentProjectInfo();
const focus=await api.dmt_SelectControl.getCurrentDocumentInfo();
if(project?.uuid!==a.expected_project_uuid||focus?.uuid!==a.pcb_uuid||focus?.parentProjectUuid!==project.uuid||focus?.documentType!==3)
  return fail("target_mismatch","The exact project PCB must be focused before physical-pad semantic inspection");
const boards=await api.dmt_Board.getAllBoardsInfo();
if(!Array.isArray(boards)||boards.length>64||boards.filter(board=>board?.parentProjectUuid===project.uuid&&board?.pcb?.uuid===a.pcb_uuid).length!==1)
  return fail("target_mismatch","The requested PCB is not uniquely associated with a Board");
const stableSource=source=>{
  if(typeof source!=="string"||new TextEncoder().encode(source).length>32*1024*1024)throw new Error("PCB source is absent or exceeds 32 MiB");
  const newline=source.indexOf("\n"),head=source.slice(0,newline<0?source.length:newline).replace(/\r$/,"");
  const split=head.indexOf("||");if(split<0)throw new Error("PCB DOCHEAD delimiter is missing");
  const shell=JSON.parse(head.slice(0,split)),body=JSON.parse(head.slice(split+2).replace(/\|$/,""));
  if(shell?.type!=="DOCHEAD"||body?.uuid!==a.pcb_uuid)throw new Error("PCB source UUID differs from the exact target");
  delete body.client;delete body.updateTime;delete body.version;
  return JSON.stringify(shell)+"||"+JSON.stringify(body)+"|"+(newline<0?"":source.slice(newline));
};
const sha256=async value=>{
  const result=await globalThis.crypto.subtle.digest("SHA-256",new TextEncoder().encode(value));
  return Array.from(new Uint8Array(result),byte=>byte.toString(16).padStart(2,"0")).join("");
};
try{
  const sourceBefore=stableSource(await api.sys_FileManager.getDocumentSource());
  const components=await api.pcb_PrimitiveComponent.getAll();
  if(!Array.isArray(components)||components.length>1000)return fail("unsupported","PCB component inventory is invalid or exceeds 1000 objects");
  const selected=new Map();
  for(const component of components){
    const designator=read(component,"getState_Designator");
    if(!a.designators.includes(designator))continue;
    if(selected.has(designator))return fail("comparison_failed","PCB contains duplicate exact component designators",{designator});
    if(typeof component.getAllPins!=="function")return fail("unsupported","PCB component has no physical-pad reader",{designator});
    const physical=await component.getAllPins();
    if(!Array.isArray(physical)||physical.length>10000||
        [...selected.values()].reduce((total,row)=>total+row.pads.length,physical.length)>10000)
      return fail("unsupported","Selected physical-pad inventory exceeds the 10000-pad limit",{designator});
    selected.set(designator,{primitive_id:read(component,"getState_PrimitiveId"),unique_id:read(component,"getState_UniqueId")??null,
      device:read(component,"getState_Component")??null,footprint:read(component,"getState_Footprint")??null,
      pads:physical.map(pad=>({primitive_id:read(pad,"getState_PrimitiveId"),
        parent_component_id:read(pad,"getState_ParentComponentPrimitiveId")??null,
        pad_number:read(pad,"getState_PadNumber"),net:read(pad,"getState_Net")??null,
        pad_type:read(pad,"getState_PadType"),pad_shape:read(pad,"getState_Pad")??null,
        hole:read(pad,"getState_Hole"),metallization:read(pad,"getState_Metallization"),
        special_pad:read(pad,"getState_SpecialPad")??null}))});
  }
  const missing=a.designators.filter(ref=>!selected.has(ref));
  if(missing.length)return fail("comparison_failed","One or more exact component designators are missing from the PCB",{missing_designators:missing});
  const sourceAfter=stableSource(await api.sys_FileManager.getDocumentSource());
  const finalProject=await api.dmt_Project.getCurrentProjectInfo(),finalFocus=await api.dmt_SelectControl.getCurrentDocumentInfo();
  if(sourceBefore!==sourceAfter||finalProject?.uuid!==project.uuid||finalFocus?.uuid!==a.pcb_uuid||
      finalFocus?.parentProjectUuid!==project.uuid||finalFocus?.documentType!==3)
    return fail("target_mismatch","PCB source, project or focus changed during pad semantic inspection");
  const records=a.designators.map(designator=>({designator,...selected.get(designator)}));
  return {ok:true,status:"observed",read_only:true,project_uuid:project.uuid,pcb_uuid:a.pcb_uuid,
    board_name:boards.find(board=>board?.parentProjectUuid===project.uuid&&board?.pcb?.uuid===a.pcb_uuid)?.name??null,
    editor_version:has("sys_Environment","getEditorCurrentVersion")?api.sys_Environment.getEditorCurrentVersion():null,
    source_document_sha256:await sha256(sourceBefore),components:records,
    component_count:records.length,physical_pad_count:records.reduce((count,row)=>count+row.pads.length,0),
    duplicate_pad_numbers:records.flatMap(row=>{
      const groups=new Map();for(const pad of row.pads)groups.set(pad.pad_number,[...(groups.get(pad.pad_number)||[]),pad]);
      return [...groups].filter(([,pads])=>pads.length>1).map(([pad_number,pads])=>({designator:row.designator,pad_number,
        physical_count:pads.length,primitive_ids:pads.map(pad=>pad.primitive_id)}));
    }),
    limitation:"This targeted read preserves physical pad instances and semantics. It does not infer pin-to-pad library mapping or prove copper connectivity."};
}catch(error){return fail("unsupported","Physical-pad semantic response does not match the verified getter contract",
  {diagnostic:{name:error?.name??null,message:String(error?.message??error).slice(0,240)}});}
