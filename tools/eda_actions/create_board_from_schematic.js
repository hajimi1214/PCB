// Create one schematic-derived Board and import its exact native schematic.
// Full PAD/NET, NC, library, and reopen checks run as separate fixed actions.
const a=__CLI__.args||{};
const api=typeof eda==="undefined"?null:eda;
const fail=(status,reason,extra={})=>({ok:false,status,reason,...extra});
const has=(group,method)=>typeof api?.[group]?.[method]==="function";
const waitComponents=async(projectUuid,pcbUuid,count)=>{
  let components=[],stable=0;
  for(let attempt=0;attempt<180;attempt++){
    const project=await api.dmt_Project.getCurrentProjectInfo();
    const focus=await api.dmt_SelectControl.getCurrentDocumentInfo();
    if(project?.uuid!==projectUuid||focus?.uuid!==pcbUuid||focus?.parentProjectUuid!==projectUuid||focus?.documentType!==3)
      return {status:"target_mismatch",components};
    components=await api.pcb_PrimitiveComponent.getAll();
    if(!Array.isArray(components))return {status:"incomplete",components};
    if(components.length>count)return {status:"unexpected_count",components};
    stable=components.length===count?stable+1:0;
    if(stable>=3)return {status:"stable",components};
    if(attempt<179)await new Promise(resolve=>setTimeout(resolve,500));
  }
  return {status:"timed_out",components};
};
const sha256=async value=>{
  const bytes=typeof value==="string"?new TextEncoder().encode(value):value;
  const hash=await globalThis.crypto.subtle.digest("SHA-256",bytes);
  return Array.from(new Uint8Array(hash),byte=>byte.toString(16).padStart(2,"0")).join("");
};
const compareText=(left,right)=>left<right?-1:left>right?1:0;
const nativeSchematicSignature=async()=>{
  const file=await api.sch_ManufactureData.getNetlistFile(undefined,"JLCEDA");
  if(!file||typeof file.arrayBuffer!=="function"||!Number.isFinite(file.size)||file.size<=0||file.size>80*1024*1024)
    throw new Error("Copied SCH native netlist is absent or exceeds the local limit");
  const bytes=await file.arrayBuffer();
  if(!(bytes instanceof ArrayBuffer)||bytes.byteLength!==file.size)throw new Error("Copied SCH native netlist size is invalid");
  const netlist=JSON.parse(new TextDecoder().decode(bytes));
  if(netlist?.projectId!==a.expected_project_uuid||!netlist.components||typeof netlist.components!=="object")
    throw new Error("Copied SCH native netlist project identity differs");
  const components=[];let pinCount=0,boardComponentCount=0;
  const unresolvedBoardComponents=[];const unknownConversionComponents=[];
  for(const [key,component] of Object.entries(netlist.components)){
    const props=component?.props,pinMap=component?.pinInfoMap;
    if(!props||typeof props!=="object"||!pinMap||typeof pinMap!=="object")throw new Error("Copied SCH component or pin map is malformed");
    const pins=Object.entries(pinMap).map(([pinKey,pin])=>{
      if(!pin||typeof pin!=="object")throw new Error("Copied SCH pin record is malformed");
      const number=typeof pin.number==="string"&&pin.number?pin.number:String(pinKey);
      return [number,typeof pin.name==="string"?pin.name:null,typeof pin.net==="string"&&pin.net?pin.net:null,
        typeof pin.pinClass==="string"?pin.pinClass:null,
        typeof pin.pinDifferentialPairClass==="string"?pin.pinDifferentialPairClass:null];
    });
    pins.sort((left,right)=>compareText(JSON.stringify(left),JSON.stringify(right)));
    pinCount+=pins.length;
    const conversion=String(props["Convert to PCB"]??"").trim().toLowerCase();
    const designator=typeof props.Designator==="string"&&props.Designator?props.Designator:key;
    if(["yes","true","1"].includes(conversion)){
      if(typeof props.Footprint==="string"&&props.Footprint)boardComponentCount++;
      else unresolvedBoardComponents.push(designator);
    }else if(!["no","false","0"].includes(conversion)){
      unknownConversionComponents.push(designator);
    }
    components.push([key,props.Designator,props["Unique ID"],props.Device,props.Footprint,props["Convert to PCB"],pins]);
  }
  components.sort((left,right)=>compareText(JSON.stringify(left),JSON.stringify(right)));
  const signaturePayload=JSON.stringify({project_uuid:netlist.projectId,components});
  return {project_uuid:netlist.projectId,component_count:components.length,board_component_count:boardComponentCount,
    unresolved_board_components:unresolvedBoardComponents,unknown_conversion_components:unknownConversionComponents,
    pin_count:pinCount,
    connectivity_signature_sha256:await sha256(signaturePayload),native_netlist_sha256:await sha256(bytes),native_netlist_bytes:file.size};
};
const semanticPcbHead=(source,pcbUuid)=>{
  if(typeof source!=="string"||new TextEncoder().encode(source).length>8*1024*1024)throw new Error("PCB source is absent or exceeds 8 MiB");
  const newline=source.indexOf("\n"),lineEnd=newline<0?source.length:newline;
  const head=source.slice(0,lineEnd).replace(/\r$/,"");const split=head.indexOf("||");
  if(split<0)throw new Error("PCB DOCHEAD delimiter is missing");
  const body=JSON.parse(head.slice(split+2).replace(/\|$/,""));
  if(body?.uuid!==pcbUuid)throw new Error(`PCB source UUID ${String(body?.uuid)} differs from the imported target ${String(pcbUuid)}`);
  delete body.updateTime;delete body.client;delete body.version;
  return JSON.stringify(body);
};
try{
  for(const [group,method] of [["dmt_Project","getCurrentProjectInfo"],["dmt_Project","waitForReady"],
    ["dmt_Board","getAllBoardsInfo"],["dmt_Board","createBoard"],["dmt_Pcb","createPcb"],
    ["dmt_Pcb","getAllPcbsInfo"],["dmt_Schematic","copySchematic"],["dmt_Schematic","getAllSchematicsInfo"],
    ["dmt_EditorControl","openDocument"],["dmt_EditorControl","activateDocument"],
    ["dmt_EditorControl","waitForDocumentReady"],["dmt_SelectControl","getCurrentDocumentInfo"],
    ["pcb_Document","importChanges"],["pcb_Document","save"],["pcb_PrimitiveComponent","getAll"],
    ["pcb_PrimitiveLine","getAll"],["pcb_PrimitiveVia","getAll"],["pcb_PrimitivePolyline","getAll"],
    ["sch_ManufactureData","getNetlistFile"],["sys_FileManager","getDocumentSource"]])
    if(!has(group,method))return fail("unsupported",`${group}.${method} is absent`);
  if(typeof a.expected_component_count!=="number"||!Number.isInteger(a.expected_component_count)||a.expected_component_count<1||a.expected_component_count>1000||
      typeof a.expected_schematic_component_count!=="number"||!Number.isInteger(a.expected_schematic_component_count)||
      a.expected_schematic_component_count<a.expected_component_count||a.expected_schematic_component_count>1000||
      typeof a.expected_pin_count!=="number"||!Number.isInteger(a.expected_pin_count)||a.expected_pin_count<1||a.expected_pin_count>100000||
      !/^[0-9a-f]{64}$/i.test(a.expected_connectivity_signature_sha256||""))
    return fail("rejected","Exact expected component/pin inventory and schematic connectivity signature are required");
  const project=await api.dmt_Project.getCurrentProjectInfo();
  if(project?.uuid!==a.expected_project_uuid)return fail("target_mismatch","Current project differs from the registered isolated copy");
  const before=await api.dmt_Board.getAllBoardsInfo();
  if(!Array.isArray(before)||before.length>64)return fail("unsupported","Pre-import Board inventory is invalid");
  const sourceRows=before.filter(board=>board?.parentProjectUuid===project.uuid&&board?.name===a.source_board_name&&board?.pcb?.uuid===a.source_pcb_uuid);
  if(sourceRows.length!==1||sourceRows[0].schematic?.uuid!==a.schematic_uuid)
    return fail("target_mismatch","Exact source Board/PCB/schematic identity changed before import");
  const source=sourceRows[0],sourceSchematicUuid=source.schematic.uuid;
  const schematics=await api.dmt_Schematic.getAllSchematicsInfo();
  if(!Array.isArray(schematics)||!schematics.some(item=>item.uuid===sourceSchematicUuid&&item.parentProjectUuid===project.uuid))
    return fail("target_mismatch","Exact source schematic is not in the isolated project");
  const layoutSchematicUuid=await api.dmt_Schematic.copySchematic(sourceSchematicUuid);
  if(typeof layoutSchematicUuid!=="string"||!layoutSchematicUuid||layoutSchematicUuid===sourceSchematicUuid)
    return fail("unavailable","EDA did not create an independent schematic copy");
  if(await api.dmt_Project.waitForReady(project.uuid,30000)!==true)
    return fail("partial","Schematic copy exists but the project tree is not ready",{layout_schematic_uuid:layoutSchematicUuid});
  const layoutBoardName=await api.dmt_Board.createBoard(layoutSchematicUuid);
  if(typeof layoutBoardName!=="string"||!layoutBoardName)
    return fail("partial","EDA did not create a Board for the copied schematic",{layout_schematic_uuid:layoutSchematicUuid});
  if(await api.dmt_Project.waitForReady(project.uuid,30000)!==true)
    return fail("partial","Schematic-only Board exists but the project tree is not ready",{layout_board_name:layoutBoardName,layout_schematic_uuid:layoutSchematicUuid});
  let boards=await api.dmt_Board.getAllBoardsInfo();
  const schematicOnly=Array.isArray(boards)?boards.filter(board=>board?.parentProjectUuid===project.uuid&&board?.name===layoutBoardName&&
    board?.schematic?.uuid===layoutSchematicUuid&&!board?.pcb?.uuid):[];
  if(schematicOnly.length!==1)return fail("partial","Copied SCH Board was not uniquely identified before PCB creation",
    {layout_board_name:layoutBoardName,layout_schematic_uuid:layoutSchematicUuid});
  const pcbUuid=await api.dmt_Pcb.createPcb(layoutBoardName);
  if(typeof pcbUuid!=="string"||!pcbUuid||pcbUuid===a.source_pcb_uuid)
    return fail("partial","EDA did not create a distinct PCB for the copied schematic",{layout_board_name:layoutBoardName,layout_schematic_uuid:layoutSchematicUuid});
  if(await api.dmt_Project.waitForReady(project.uuid,30000)!==true)
    return fail("partial","PCB creation returned but the project tree did not settle",{layout_board_name:layoutBoardName,layout_schematic_uuid:layoutSchematicUuid,layout_pcb_uuid:pcbUuid});
  let pcbs=[],targets=[];
  for(let attempt=0;attempt<20;attempt++){
    boards=await api.dmt_Board.getAllBoardsInfo();pcbs=await api.dmt_Pcb.getAllPcbsInfo();
    targets=Array.isArray(boards)?boards.filter(board=>board?.parentProjectUuid===project.uuid&&board?.name===layoutBoardName&&
      board?.pcb?.uuid===pcbUuid&&board?.schematic?.uuid===layoutSchematicUuid):[];
    if(targets.length===1&&Array.isArray(pcbs)&&pcbs.some(item=>item.uuid===pcbUuid&&item.parentProjectUuid===project.uuid))break;
    if(attempt<19)await new Promise(resolve=>setTimeout(resolve,250));
  }
  if(targets.length!==1||!Array.isArray(pcbs)||!pcbs.some(item=>item.uuid===pcbUuid&&item.parentProjectUuid===project.uuid))
    return fail("partial","Exact new Board/PCB association could not be verified",{layout_board_name:layoutBoardName,layout_schematic_uuid:layoutSchematicUuid,layout_pcb_uuid:pcbUuid});
  const targetPage=targets[0].schematic?.page?.[0];
  if(!targetPage?.uuid)return fail("unsupported","Copied schematic has no page for native connectivity verification");
  const pageTab=await api.dmt_EditorControl.openDocument(targetPage.uuid);
  if(typeof pageTab!=="string"||!pageTab||await api.dmt_EditorControl.activateDocument(pageTab)!==true||
      await api.dmt_EditorControl.waitForDocumentReady(pageTab,30000)!==true)
    return fail("unavailable","Copied SCH page could not be opened for pre-import connectivity verification");
  const pageFocus=await api.dmt_SelectControl.getCurrentDocumentInfo();
  if(pageFocus?.uuid!==targetPage.uuid||pageFocus?.parentProjectUuid!==project.uuid||pageFocus?.documentType!==1)
    return fail("target_mismatch","Copied SCH page focus differs before source signature verification");
  const copiedSchematic=await nativeSchematicSignature();
  if(copiedSchematic.project_uuid!==project.uuid||copiedSchematic.component_count!==a.expected_schematic_component_count||
      copiedSchematic.board_component_count!==a.expected_component_count||
      copiedSchematic.unresolved_board_components.length!==0||copiedSchematic.unknown_conversion_components.length!==0||
      copiedSchematic.pin_count!==a.expected_pin_count||copiedSchematic.connectivity_signature_sha256!==a.expected_connectivity_signature_sha256)
    return fail("source_changed","Copied schematic connectivity signature differs from the registered pre-import baseline",
      {expected_connectivity_signature_sha256:a.expected_connectivity_signature_sha256,copied_schematic:copiedSchematic});
  const tab=await api.dmt_EditorControl.openDocument(pcbUuid);
  if(typeof tab!=="string"||!tab||await api.dmt_EditorControl.activateDocument(tab)!==true||
      await api.dmt_EditorControl.waitForDocumentReady(tab,30000)!==true)
    return fail("unavailable","Exact target PCB could not be opened before importChanges");
  const focus=await api.dmt_SelectControl.getCurrentDocumentInfo();
  if(focus?.uuid!==pcbUuid||focus?.parentProjectUuid!==project.uuid||focus?.documentType!==3)
    return fail("target_mismatch","Exact target PCB focus differs before importChanges");
  const initialComponents=await api.pcb_PrimitiveComponent.getAll();
  const initialLines=await api.pcb_PrimitiveLine.getAll(),initialVias=await api.pcb_PrimitiveVia.getAll();
  const initialOutlines=await api.pcb_PrimitivePolyline.getAll("",11);
  if(!Array.isArray(initialComponents)||initialComponents.length||!Array.isArray(initialLines)||initialLines.length||
      !Array.isArray(initialVias)||initialVias.length||!Array.isArray(initialOutlines)||initialOutlines.length)
    return fail("partial","New PCB is not empty before schematic import",{initial_component_count:initialComponents?.length??null,
      initial_track_count:initialLines?.length??null,initial_via_count:initialVias?.length??null,initial_outline_count:initialOutlines?.length??null});
  const imported=await api.pcb_Document.importChanges(layoutSchematicUuid,true);
  if(imported!==true)return fail("partial","EDA did not complete importChanges for the exact copied schematic",
    {layout_board_name:layoutBoardName,layout_schematic_uuid:layoutSchematicUuid,layout_pcb_uuid:pcbUuid,import_returned:false});
  const inventory=await waitComponents(project.uuid,pcbUuid,a.expected_component_count);
  if(inventory.status!=="stable")return fail(inventory.status==="target_mismatch"?"target_mismatch":"partial",
    "Import has not reached the full expected component inventory and three stable reads",
    {expected_component_count:a.expected_component_count,component_count:inventory.components?.length??null,wait_status:inventory.status,
      layout_board_name:layoutBoardName,layout_pcb_uuid:pcbUuid,layout_schematic_uuid:layoutSchematicUuid,import_returned:true});
  const lines=await api.pcb_PrimitiveLine.getAll(),vias=await api.pcb_PrimitiveVia.getAll(),outlines=await api.pcb_PrimitivePolyline.getAll("",11);
  boards=await api.dmt_Board.getAllBoardsInfo();
  const finalTarget=Array.isArray(boards)?boards.filter(board=>board?.parentProjectUuid===project.uuid&&board?.name===layoutBoardName&&
    board?.pcb?.uuid===pcbUuid&&board?.schematic?.uuid===layoutSchematicUuid):[];
  const finalSource=Array.isArray(boards)?boards.filter(board=>board?.parentProjectUuid===project.uuid&&board?.name===source.name&&
    board?.pcb?.uuid===source.pcb.uuid&&board?.schematic?.uuid===sourceSchematicUuid):[];
  if(finalTarget.length!==1||finalSource.length!==1||!Array.isArray(lines)||lines.length||!Array.isArray(vias)||vias.length||!Array.isArray(outlines)||outlines.length)
    return fail("partial","Full component inventory, empty geometry, or exact source preservation check failed",
      {component_count:inventory.components.length,expected_component_count:a.expected_component_count,
       track_count:lines?.length??null,via_count:vias?.length??null,outline_count:outlines?.length??null,source_board_preserved:finalSource.length===1});
  const sourceBefore=semanticPcbHead(await api.sys_FileManager.getDocumentSource(),pcbUuid);
  if(await api.pcb_Document.save()!==true)return fail("save_failed","Native imported PCB save did not return true",
    {layout_board_name:layoutBoardName,layout_pcb_uuid:pcbUuid,layout_schematic_uuid:layoutSchematicUuid});
  if(await api.dmt_Project.waitForReady(project.uuid,30000)!==true)return fail("save_unverified","Project did not settle after initial import save");
  await new Promise(resolve=>setTimeout(resolve,1200));
  const sourceAfter=semanticPcbHead(await api.sys_FileManager.getDocumentSource(),pcbUuid);
  const sourceAfterHash=await sha256(sourceAfter);
  if(await sha256(sourceBefore)!==sourceAfterHash)return fail("save_unverified","PCB source changed semantically while saving");
  const savedFocus=await api.dmt_SelectControl.getCurrentDocumentInfo();
  if(savedFocus?.uuid!==pcbUuid||savedFocus?.parentProjectUuid!==project.uuid||savedFocus?.documentType!==3)
    return fail("target_mismatch","Project focus changed after initial import save");
  return {ok:true,status:"imported_pending_validation",project_uuid:project.uuid,
    source_board_name:source.name,source_pcb_uuid:source.pcb.uuid,source_schematic_uuid:sourceSchematicUuid,
    source_board_still_present:true,source_board_association_unchanged:true,
    board_name:layoutBoardName,pcb_uuid:pcbUuid,schematic_uuid:layoutSchematicUuid,
    expected_component_count:a.expected_component_count,component_count:inventory.components.length,
    expected_schematic_component_count:a.expected_schematic_component_count,
    schematic_component_count:copiedSchematic.component_count,
    expected_pin_count:a.expected_pin_count,imported_schematic_connectivity_signature_sha256:copiedSchematic.connectivity_signature_sha256,
    copied_schematic_native_netlist_sha256:copiedSchematic.native_netlist_sha256,import_returned:true,
    existing_track_count:0,existing_via_count:0,existing_outline_count:0,
    layout_copied:false,layout_ready_for_placement:false,comparison_status:"pending",validation_required:true,
    import_save:{returned_true:true,source_semantic_sha256:sourceAfterHash}};
}catch(error){return fail("rejected",String(error?.message??error));}
