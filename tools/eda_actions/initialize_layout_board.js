// Resume one exact fresh Board from its copied schematic, optionally creating its missing PCB.
const a=__CLI__.args||{};
const api=typeof eda==="undefined"?null:eda;
const fail=(status,reason,extra={})=>({ok:false,status,reason,...extra});
const waitForImportedComponents=async(projectUuid,pcbUuid,expectedCount=null)=>{
  let components=[],stable=0;
  for(let attempt=0;attempt<40;attempt++){
    const projectNow=await api.dmt_Project.getCurrentProjectInfo();
    const focusNow=await api.dmt_SelectControl.getCurrentDocumentInfo();
    if(projectNow?.uuid!==projectUuid||focusNow?.uuid!==pcbUuid||
        focusNow?.parentProjectUuid!==projectUuid||focusNow?.documentType!==3)
      return {status:"target_mismatch",components};
    components=await api.pcb_PrimitiveComponent.getAll();
    if(!Array.isArray(components))return {status:"incomplete",components};
    if(expectedCount!==null){
      if(components.length>expectedCount)return {status:"unexpected_count",components};
      stable=components.length===expectedCount?stable+1:0;
      if(stable>=3)return {status:"observed",components};
    }else if(components.length>0)return {status:"observed",components};
    if(attempt<39)await new Promise(resolve=>setTimeout(resolve,500));
  }
  return {status:"timed_out",components};
};
const nativeSchematicSignature=async(projectUuid,pageUuid)=>{
  const tab=await api.dmt_EditorControl.openDocument(pageUuid);
  if(typeof tab!=="string"||!tab||await api.dmt_EditorControl.activateDocument(tab)!==true||
      await api.dmt_EditorControl.waitForDocumentReady(tab,30000)!==true)
    throw new Error("Exact layout schematic page could not be opened for connectivity fingerprint verification");
  const focus=await api.dmt_SelectControl.getCurrentDocumentInfo();
  if(focus?.uuid!==pageUuid||focus?.parentProjectUuid!==projectUuid||focus?.documentType!==1)
    throw new Error("Schematic connectivity fingerprint was read from a different document");
  const file=await api.sch_ManufactureData.getNetlistFile(undefined,"JLCEDA");
  if(!file||typeof file.arrayBuffer!=="function"||!Number.isFinite(file.size)||file.size<=0||file.size>80*1024*1024)
    throw new Error("Exact layout schematic native netlist is absent or exceeds the local limit");
  const bytes=await file.arrayBuffer();
  if(!(bytes instanceof ArrayBuffer)||bytes.byteLength!==file.size)
    throw new Error("Exact layout schematic native netlist size is invalid");
  const netlist=JSON.parse(new TextDecoder().decode(bytes));
  if(netlist?.projectId!==projectUuid||!netlist.components||typeof netlist.components!=="object")
    throw new Error("Exact layout schematic native netlist project identity differs");
  const compareText=(left,right)=>left<right?-1:left>right?1:0;
  const components=[];let pinCount=0;
  for(const [key,component] of Object.entries(netlist.components)){
    const props=component?.props,pinMap=component?.pinInfoMap;
    if(!props||typeof props!=="object"||!pinMap||typeof pinMap!=="object")
      throw new Error("Exact layout schematic component or pin map is malformed");
    const pins=Object.entries(pinMap).map(([pinKey,pin])=>{
      if(!pin||typeof pin!=="object")throw new Error("Exact layout schematic pin record is malformed");
      const number=typeof pin.number==="string"&&pin.number?pin.number:String(pinKey);
      return [number,typeof pin.name==="string"?pin.name:null,typeof pin.net==="string"&&pin.net?pin.net:null,
        typeof pin.pinClass==="string"?pin.pinClass:null,
        typeof pin.pinDifferentialPairClass==="string"?pin.pinDifferentialPairClass:null];
    });
    pins.sort((left,right)=>compareText(JSON.stringify(left),JSON.stringify(right)));
    pinCount+=pins.length;
    components.push([key,props.Designator,props["Unique ID"],props.Device,props.Footprint,props["Convert to PCB"],pins]);
  }
  components.sort((left,right)=>compareText(JSON.stringify(left),JSON.stringify(right)));
  const canonical=JSON.stringify({project_uuid:netlist.projectId,components});
  const hash=await globalThis.crypto.subtle.digest("SHA-256",new TextEncoder().encode(canonical));
  return {project_uuid:netlist.projectId,component_count:components.length,pin_count:pinCount,
    connectivity_signature_sha256:Array.from(new Uint8Array(hash),byte=>byte.toString(16).padStart(2,"0")).join("")};
};
try{
  for(const [group,method] of [
    ["dmt_Project","getCurrentProjectInfo"],["dmt_Project","openProject"],["dmt_Project","waitForReady"],
    ["dmt_Board","getAllBoardsInfo"],["dmt_Pcb","getAllPcbsInfo"],
    ["dmt_Pcb","createPcb"],["dmt_Schematic","getAllSchematicsInfo"],
    ["dmt_EditorControl","openDocument"],["dmt_EditorControl","activateDocument"],
    ["dmt_EditorControl","waitForDocumentReady"],["dmt_SelectControl","getCurrentDocumentInfo"],
    ["pcb_Document","importChanges"],["pcb_PrimitiveComponent","getAll"],
    ["pcb_PrimitiveLine","getAll"],["pcb_PrimitiveVia","getAll"],
    ["pcb_PrimitivePolyline","getAll"],["pcb_Net","getAllNetsName"]
  ]) if(typeof api?.[group]?.[method]!=="function")return fail("unsupported",`${group}.${method} is absent`);
  let project=await api.dmt_Project.getCurrentProjectInfo();
  if(project?.uuid!==a.expected_project_uuid){
    if(project?.uuid)return fail("target_mismatch","A different project is already open; refusing to switch it");
    if(await api.dmt_Project.openProject(a.expected_project_uuid)!==true||
        await api.dmt_Project.waitForReady(a.expected_project_uuid,30000)!==true)
      return fail("unavailable","Registered reference project could not be opened in the blank session");
    project=await api.dmt_Project.getCurrentProjectInfo();
    if(project?.uuid!==a.expected_project_uuid)return fail("target_mismatch","Opened project identity differs from the registered reference");
  }
  if(await api.dmt_Project.waitForReady(project.uuid,30000)!==true)return fail("unavailable","Project tree is not ready");
  let boards=await api.dmt_Board.getAllBoardsInfo();
  let pcbs=await api.dmt_Pcb.getAllPcbsInfo();
  const schematics=await api.dmt_Schematic.getAllSchematicsInfo();
  if(!Array.isArray(boards)||!Array.isArray(pcbs)||!Array.isArray(schematics)||
      boards.length>64||pcbs.length>128||schematics.length>128)
    return fail("unsupported","Project document inventory is invalid or exceeds local limits");
  const signatureArgumentsProvided=a.expected_component_count!==undefined||a.expected_pin_count!==undefined||
    a.expected_connectivity_signature_sha256!==undefined;
  if(signatureArgumentsProvided&&
      (typeof a.expected_component_count!=="number"||!Number.isInteger(a.expected_component_count)||a.expected_component_count<1||a.expected_component_count>1000||
       typeof a.expected_pin_count!=="number"||!Number.isInteger(a.expected_pin_count)||a.expected_pin_count<1||a.expected_pin_count>100000||
       !/^[0-9a-f]{64}$/i.test(a.expected_connectivity_signature_sha256||"")))
    return fail("rejected","Exact expected component/pin counts and connectivity signature must be supplied together");
  if(a.layout_pcb_uuid&&!signatureArgumentsProvided)
    return fail("rejected","Import into an existing recovered PCB requires a persisted SCH connectivity fingerprint");
  const source=boards.filter(board=>board?.parentProjectUuid===project.uuid&&
    board?.name===a.source_board_name&&board?.pcb?.uuid===a.source_pcb_uuid);
  const target=boards.filter(board=>board?.parentProjectUuid===project.uuid&&
    board?.name===a.layout_board_name&&board?.schematic?.uuid===a.layout_schematic_uuid);
  if(source.length!==1||source[0].pcb.uuid===a.layout_pcb_uuid||target.length!==1||
      a.layout_schematic_uuid===a.source_schematic_uuid||
      source[0].schematic?.uuid!==a.source_schematic_uuid||
      !schematics.some(item=>item.uuid===a.source_schematic_uuid&&item.parentProjectUuid===project.uuid)||
      !schematics.some(item=>item.uuid===a.layout_schematic_uuid&&item.parentProjectUuid===project.uuid))
    return fail("target_mismatch","Source and layout Board/schematic identities are not exact project documents");
  const sourceSchematicBefore=source[0].schematic?.uuid??null;
  let preimportSchematicSignature=null;
  if(signatureArgumentsProvided){
    if(typeof api.sch_ManufactureData?.getNetlistFile!=="function")
      return fail("unsupported","sch_ManufactureData.getNetlistFile is absent");
    const targetPage=target[0].schematic?.page?.[0];
    if(!targetPage?.uuid)return fail("unsupported","Target schematic has no page for connectivity fingerprint verification");
    preimportSchematicSignature=await nativeSchematicSignature(project.uuid,targetPage.uuid);
    if(preimportSchematicSignature.component_count!==a.expected_component_count||
        preimportSchematicSignature.pin_count!==a.expected_pin_count||
        preimportSchematicSignature.connectivity_signature_sha256!==a.expected_connectivity_signature_sha256)
      return fail("source_changed","Target schematic connectivity differs from the registered pre-import fingerprint",
        {expected_component_count:a.expected_component_count,expected_pin_count:a.expected_pin_count,
         expected_connectivity_signature_sha256:a.expected_connectivity_signature_sha256,
         observed_schematic_signature:preimportSchematicSignature});
  }
  let pcbUuid=a.layout_pcb_uuid||null;
  let createdPcb=false;
  if(pcbUuid){
    if(target[0].pcb?.uuid!==pcbUuid||!Array.isArray(pcbs)||
        !pcbs.some(pcb=>pcb?.uuid===pcbUuid&&pcb?.parentProjectUuid===project.uuid))
      return fail("target_mismatch","The supplied layout PCB is not attached to the exact layout Board");
  }else{
    if(target[0].pcb?.uuid)return fail("target_mismatch","Layout Board already has a PCB; supply its exact UUID");
    pcbUuid=await api.dmt_Pcb.createPcb(a.layout_board_name);
    if(typeof pcbUuid!=="string"||!pcbUuid||pcbUuid===a.source_pcb_uuid)
      return fail("partial","EDA did not return a PCB attached to the exact orphan Board",
        {layout_board_name:a.layout_board_name,layout_schematic_uuid:a.layout_schematic_uuid});
    createdPcb=true;
    if(await api.dmt_Project.waitForReady(project.uuid,30000)!==true)
      return fail("partial","PCB creation started but the project tree did not settle",
        {layout_board_name:a.layout_board_name,layout_schematic_uuid:a.layout_schematic_uuid,layout_pcb_uuid:pcbUuid});
    boards=await api.dmt_Board.getAllBoardsInfo();
    pcbs=await api.dmt_Pcb.getAllPcbsInfo();
  }
  const sourceAfterCreate=Array.isArray(boards)?boards.filter(board=>board?.parentProjectUuid===project.uuid&&
    board?.name===a.source_board_name&&board?.pcb?.uuid===a.source_pcb_uuid):[];
  const targetAfterCreate=Array.isArray(boards)?boards.filter(board=>board?.parentProjectUuid===project.uuid&&
    board?.name===a.layout_board_name&&board?.pcb?.uuid===pcbUuid&&board?.schematic?.uuid===a.layout_schematic_uuid):[];
  if(sourceAfterCreate.length!==1||targetAfterCreate.length!==1||
      (sourceAfterCreate[0].schematic?.uuid??null)!==sourceSchematicBefore||
      !Array.isArray(pcbs)||!pcbs.some(pcb=>pcb?.uuid===pcbUuid&&pcb?.parentProjectUuid===project.uuid))
    return fail("partial","Source preservation or exact fresh Board/PCB association could not be verified",
      {source_board_still_present:sourceAfterCreate.length===1,source_board_association_unchanged:sourceAfterCreate.length===1&&
        (sourceAfterCreate[0].schematic?.uuid??null)===sourceSchematicBefore,layout_board_name:a.layout_board_name,
       layout_pcb_uuid:pcbUuid,layout_schematic_uuid:a.layout_schematic_uuid,layout_pcb_created:createdPcb});
  const opened=await api.dmt_EditorControl.openDocument(pcbUuid);
  if(typeof opened!=="string"||!opened||await api.dmt_EditorControl.activateDocument(opened)!==true||
      await api.dmt_EditorControl.waitForDocumentReady(opened,30000)!==true)
    return fail("unavailable","The exact fresh-layout PCB could not be activated",
      {layout_pcb_uuid:pcbUuid,layout_pcb_created:createdPcb});
  const focus=await api.dmt_SelectControl.getCurrentDocumentInfo();
  if(focus?.uuid!==pcbUuid||focus?.parentProjectUuid!==project.uuid||focus?.documentType!==3)
    return fail("target_mismatch","Focus changed before fresh schematic import",{layout_pcb_uuid:pcbUuid});
  const initialComponents=await api.pcb_PrimitiveComponent.getAll();
  const initialLines=await api.pcb_PrimitiveLine.getAll();
  const initialVias=await api.pcb_PrimitiveVia.getAll();
  const initialOutlines=await api.pcb_PrimitivePolyline.getAll("",11);
  if(!Array.isArray(initialComponents)||!Array.isArray(initialLines)||!Array.isArray(initialVias)||
      !Array.isArray(initialOutlines)||initialLines.length!==0||
      initialVias.length!==0||initialOutlines.length!==0)
    return fail("partial","The target PCB has invalid component or geometry readback before schematic import",
      {layout_pcb_uuid:pcbUuid,layout_pcb_created:createdPcb,initial_component_count:initialComponents?.length??null,
       initial_track_count:initialLines?.length??null,initial_via_count:initialVias?.length??null,
       initial_outline_count:initialOutlines?.length??null});
  const importResults=[];
  let imported=initialComponents.length>0;
  let components=initialComponents;
  if(imported){
    importResults.push({preexisting_component_inventory:true,import_skipped:true});
  }else{
    imported=await api.pcb_Document.importChanges(a.layout_schematic_uuid,true);
    importResults.push({explicit_schematic_uuid:true,force:true,result:imported===true});
    components=imported===true?
      (await waitForImportedComponents(project.uuid,pcbUuid,
        signatureArgumentsProvided?a.expected_component_count:null)).components:await api.pcb_PrimitiveComponent.getAll();
  }
  if(imported!==true||!Array.isArray(components)||components.length===0||
      (signatureArgumentsProvided&&components.length!==a.expected_component_count))
    return fail("partial","EDA did not import the associated copied schematic",
      {layout_pcb_uuid:pcbUuid,layout_pcb_created:createdPcb,import_results:importResults,
       component_count:components?.length??null,
       import_returned:importResults[importResults.length-1]?.result===true});
  const lines=await api.pcb_PrimitiveLine.getAll();
  const vias=await api.pcb_PrimitiveVia.getAll();
  const outlines=await api.pcb_PrimitivePolyline.getAll("",11);
  const nets=await api.pcb_Net.getAllNetsName();
  const finalFocus=await api.dmt_SelectControl.getCurrentDocumentInfo();
  const finalBoards=await api.dmt_Board.getAllBoardsInfo();
  const finalSource=Array.isArray(finalBoards)?finalBoards.filter(board=>board?.parentProjectUuid===project.uuid&&
    board?.name===a.source_board_name&&board?.pcb?.uuid===a.source_pcb_uuid):[];
  const finalTarget=Array.isArray(finalBoards)?finalBoards.filter(board=>board?.parentProjectUuid===project.uuid&&
    board?.name===a.layout_board_name&&board?.pcb?.uuid===pcbUuid&&board?.schematic?.uuid===a.layout_schematic_uuid):[];
  if(finalFocus?.uuid!==pcbUuid||finalFocus?.parentProjectUuid!==project.uuid||finalFocus?.documentType!==3)
    return fail("target_mismatch","Focus changed during fresh PCB verification",{layout_pcb_uuid:pcbUuid});
  if(finalSource.length!==1||finalTarget.length!==1||
      (finalSource[0].schematic?.uuid??null)!==sourceSchematicBefore||
      !Array.isArray(components)||components.length===0||!Array.isArray(nets)||nets.length===0||
      !Array.isArray(lines)||lines.length!==0||!Array.isArray(vias)||vias.length!==0||
      !Array.isArray(outlines)||outlines.length!==0)
    return fail("partial","Imported schematic inventory or empty-board/source-preservation checks failed",
      {layout_pcb_uuid:pcbUuid,source_board_still_present:finalSource.length===1,
       source_board_association_unchanged:finalSource.length===1&&(finalSource[0].schematic?.uuid??null)===sourceSchematicBefore,
       component_count:components?.length??null,net_count:nets?.length??null,track_count:lines?.length??null,
       via_count:vias?.length??null,outline_count:outlines?.length??null,import_results:importResults});
  return {ok:true,status:"fresh_board_ready",project_uuid:project.uuid,source_board_name:a.source_board_name,
    source_pcb_uuid:a.source_pcb_uuid,source_board_still_present:true,
    source_board_association_intact:finalSource[0].schematic?.uuid===a.source_schematic_uuid,
     source_board_association_unchanged:true,layout_board_name:a.layout_board_name,layout_pcb_uuid:pcbUuid,
    layout_schematic_uuid:a.layout_schematic_uuid,layout_pcb_created:createdPcb,component_count:components.length,
    expected_component_count:signatureArgumentsProvided?a.expected_component_count:null,
    expected_pin_count:signatureArgumentsProvided?a.expected_pin_count:null,
    preimport_schematic_signature:preimportSchematicSignature,
    net_count:nets.length,import_returned:imported===true,import_results:importResults,existing_track_count:lines.length,existing_via_count:vias.length,
    existing_outline_count:outlines.length,layout_ready_for_placement:true,layout_copied:false};
}catch(error){return fail("rejected",String(error?.message??error));}
