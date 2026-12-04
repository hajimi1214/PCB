// Create the first, empty PCB document for one exact schematic-only Board.
// The caller records this as one native write attempt and must not replay partial results.
const a=__CLI__.args||{};
const api=typeof eda==="undefined"?null:eda;
const fail=(status,reason,extra={})=>({ok:false,status,reason,attempt_id:a.attempt_id,...extra});
const has=(group,method)=>typeof api?.[group]?.[method]==="function";
const uuid=value=>typeof value==="string"&&/^[0-9a-f]{8,64}$/i.test(value);
const projectMatches=async()=>{
  const project=await api.dmt_Project.getCurrentProjectInfo();
  return project?.uuid===a.expected_project_uuid;
};
const focusMatches=async pcbUuid=>{
  const [project,focus]=await Promise.all([
    api.dmt_Project.getCurrentProjectInfo(),api.dmt_SelectControl.getCurrentDocumentInfo()
  ]);
  return project?.uuid===a.expected_project_uuid&&focus?.uuid===pcbUuid&&
    focus?.parentProjectUuid===a.expected_project_uuid&&focus?.documentType===3;
};
const readEmptyInventory=async()=>{
  const [components,nets,tracks,vias,outlines]=await Promise.all([
    api.pcb_PrimitiveComponent.getAll(),api.pcb_Net.getAllNetsName(),api.pcb_PrimitiveLine.getAll(),
    api.pcb_PrimitiveVia.getAll(),api.pcb_PrimitivePolyline.getAll("",11)
  ]);
  if(!Array.isArray(components)||components.length>1000||!Array.isArray(nets)||nets.length>10000||
     !Array.isArray(tracks)||tracks.length>100000||!Array.isArray(vias)||vias.length>20000||
     !Array.isArray(outlines)||outlines.length>128)
    throw new Error("New PCB component, net, track, via, or outline inventory is invalid");
  return {component_count:components.length,net_count:nets.length,track_count:tracks.length,
    via_count:vias.length,outline_count:outlines.length};
};
const exactBoardAssociation=async pcbUuid=>{
  const [boards,pcbs]=await Promise.all([
    api.dmt_Board.getAllBoardsInfo(),api.dmt_Pcb.getAllPcbsInfo()
  ]);
  if(!Array.isArray(boards)||!Array.isArray(pcbs))return false;
  const boardRows=boards.filter(board=>board?.parentProjectUuid===a.expected_project_uuid&&
    board?.name===a.board_name&&board?.pcb?.uuid===pcbUuid&&board?.schematic?.uuid===a.schematic_uuid);
  return boards.length===1&&pcbs.length===1&&boardRows.length===1&&
    pcbs[0]?.uuid===pcbUuid&&pcbs[0]?.parentProjectUuid===a.expected_project_uuid;
};

try{
  const required=[
    ["dmt_Project","getCurrentProjectInfo"],["dmt_Project","waitForReady"],
    ["dmt_Board","getAllBoardsInfo"],["dmt_Schematic","getAllSchematicsInfo"],
    ["dmt_Pcb","getAllPcbsInfo"],["dmt_Pcb","createPcb"],
    ["dmt_EditorControl","openDocument"],["dmt_EditorControl","activateDocument"],
    ["dmt_EditorControl","waitForDocumentReady"],["dmt_SelectControl","getCurrentDocumentInfo"],
    ["pcb_Document","save"],["pcb_PrimitiveComponent","getAll"],["pcb_Net","getAllNetsName"],
    ["pcb_PrimitiveLine","getAll"],["pcb_PrimitiveVia","getAll"],["pcb_PrimitivePolyline","getAll"]
  ];
  for(const [group,method] of required)
    if(!has(group,method))return fail("unsupported",`${group}.${method} is absent`,
      {write_started:false,retry_allowed:true});
  if(!uuid(a.expected_project_uuid)||!uuid(a.schematic_uuid)||!uuid(a.page_uuid)||
     typeof a.board_name!=="string"||!a.board_name||a.board_name.length>128||
     !/^[0-9a-f]{32}$/i.test(a.attempt_id||""))
    return fail("rejected","Exact project, Board, SCH page, and attempt identities are required",
      {write_started:false,retry_allowed:true});

  if(!await projectMatches())return fail("target_mismatch","Current project differs from the registered schematic-only copy",
    {write_started:false,retry_allowed:true});
  if(await api.dmt_Project.waitForReady(a.expected_project_uuid,30000)!==true)
    return fail("unavailable","Exact local project is not ready",{write_started:false,retry_allowed:true});
  const [boards,pcbs,schematics]=await Promise.all([
    api.dmt_Board.getAllBoardsInfo(),api.dmt_Pcb.getAllPcbsInfo(),api.dmt_Schematic.getAllSchematicsInfo()
  ]);
  if(!Array.isArray(boards)||boards.length!==1||!Array.isArray(pcbs)||pcbs.length!==0||
     !Array.isArray(schematics)||schematics.length!==1)
    return fail("precondition_failed","Expected exactly one Board/SCH and no PCB documents in the local project",
      {write_started:false,retry_allowed:true});
  const boardRows=boards.filter(board=>board?.parentProjectUuid===a.expected_project_uuid&&
    board?.name===a.board_name&&!board?.pcb?.uuid&&board?.schematic?.uuid===a.schematic_uuid);
  const schematicRows=schematics.filter(schematic=>schematic?.parentProjectUuid===a.expected_project_uuid&&
    schematic?.uuid===a.schematic_uuid);
  const pages=schematicRows.length===1?schematicRows[0].page:undefined;
  if(boardRows.length!==1||schematicRows.length!==1||!Array.isArray(pages)||
     pages.filter(page=>page?.uuid===a.page_uuid).length!==1)
    return fail("target_mismatch","Exact empty Board and linked SCH page do not match the registered project",
      {write_started:false,retry_allowed:true});

  let writeStarted=false;
  let pcbUuid=null;
  try{
    writeStarted=true;
    pcbUuid=await api.dmt_Pcb.createPcb(a.board_name);
    if(!uuid(pcbUuid))return fail("partial","EDA did not return a PCB UUID after createPcb",
      {write_started:true,pcb_created:null,retry_allowed:false,board_name:a.board_name,schematic_uuid:a.schematic_uuid});
    if(await api.dmt_Project.waitForReady(a.expected_project_uuid,30000)!==true)
      return fail("partial","PCB document was created but the project tree did not settle",
        {write_started:true,pcb_created:true,retry_allowed:false,board_name:a.board_name,
         pcb_uuid:pcbUuid,schematic_uuid:a.schematic_uuid});
    let associated=false;
    for(let attempt=0;attempt<20;attempt++){
      associated=await exactBoardAssociation(pcbUuid);
      if(associated)break;
      if(attempt<19)await new Promise(resolve=>setTimeout(resolve,250));
    }
    if(!associated)return fail("partial","PCB was not uniquely attached to the exact Board and SCH",
      {write_started:true,pcb_created:true,retry_allowed:false,board_name:a.board_name,
       pcb_uuid:pcbUuid,schematic_uuid:a.schematic_uuid});

    const tab=await api.dmt_EditorControl.openDocument(pcbUuid);
    if(typeof tab!=="string"||!tab||await api.dmt_EditorControl.activateDocument(tab)!==true||
       await api.dmt_EditorControl.waitForDocumentReady(tab,30000)!==true||!await focusMatches(pcbUuid))
      return fail("partial","Exact new PCB document could not be focused",
        {write_started:true,pcb_created:true,retry_allowed:false,board_name:a.board_name,
         pcb_uuid:pcbUuid,schematic_uuid:a.schematic_uuid});
    let inventory=await readEmptyInventory();
    if(inventory.component_count||inventory.net_count||inventory.track_count||inventory.via_count||inventory.outline_count)
      return fail("partial","New PCB is not empty before save",
        {write_started:true,pcb_created:true,retry_allowed:false,board_name:a.board_name,
         pcb_uuid:pcbUuid,schematic_uuid:a.schematic_uuid,inventory});
    if(await api.pcb_Document.save()!==true)
      return fail("save_unverified","Native empty PCB save was not confirmed",
        {write_started:true,pcb_created:true,retry_allowed:false,board_name:a.board_name,
         pcb_uuid:pcbUuid,schematic_uuid:a.schematic_uuid,inventory});
    if(await api.dmt_Project.waitForReady(a.expected_project_uuid,30000)!==true||!await focusMatches(pcbUuid))
      return fail("save_unverified","Project or PCB focus did not settle after save",
        {write_started:true,pcb_created:true,retry_allowed:false,board_name:a.board_name,
         pcb_uuid:pcbUuid,schematic_uuid:a.schematic_uuid,inventory});
    associated=await exactBoardAssociation(pcbUuid);
    inventory=await readEmptyInventory();
    if(!associated||inventory.component_count||inventory.net_count||inventory.track_count||
       inventory.via_count||inventory.outline_count)
      return fail("save_unverified","Board association or empty inventory changed after save",
        {write_started:true,pcb_created:true,retry_allowed:false,board_name:a.board_name,
         pcb_uuid:pcbUuid,schematic_uuid:a.schematic_uuid,inventory});
    return {ok:true,status:"empty_schematic_only_pcb_created",attempt_id:a.attempt_id,
      project_uuid:a.expected_project_uuid,board_name:a.board_name,pcb_uuid:pcbUuid,
      schematic_uuid:a.schematic_uuid,page_uuid:a.page_uuid,inventory,native_save_returned_true:true,
      write_started:true,pcb_created:true,retry_allowed:false,
      limitation:"The PCB is empty. Schematic import, component/Pad/Net comparison, placement, DRC, and manufacturing require separate actions."};
  }catch(error){
    return fail("outcome_unknown",String(error?.message??error).slice(0,300),
      {write_started:writeStarted,pcb_created:pcbUuid?true:null,retry_allowed:false,
       board_name:a.board_name,pcb_uuid:pcbUuid,schematic_uuid:a.schematic_uuid});
  }
}catch(error){
  return fail("precondition_failed",String(error?.message??error).slice(0,300),
    {write_started:false,retry_allowed:true});
}
