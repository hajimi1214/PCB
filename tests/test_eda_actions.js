// Run the fixed action bodies in isolated AsyncFunction mocks. No live EDA calls.
const assert = require("node:assert/strict");
const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");

const ACTION_DIR = path.resolve(__dirname, "../tools/eda_actions");
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
const NOW = 1_800_000_000_000;
class FixedDate extends Date { static now() { return NOW; } }

function stableJson(value) {
  if (Array.isArray(value)) return value.map(stableJson);
  if (value && typeof value === "object")
    return Object.fromEntries(Object.keys(value).sort().map(key => [key, stableJson(value[key])]));
  return value;
}

function semanticSourceHash(text) {
  const lines=text.split("\n");
  const split=lines[0].indexOf("||");
  const shell=JSON.parse(lines[0].slice(0,split));
  const header=JSON.parse(lines[0].slice(split+2).replace(/\|$/,""));
  delete header.updateTime;delete header.client;delete header.version;
  lines[0]=`${JSON.stringify(shell)}||${JSON.stringify(stableJson(header))}|`;
  const canonical = lines.map(line => {
    const carriageReturn = line.endsWith("\r") ? "\r" : "";
    const record = carriageReturn ? line.slice(0, -1) : line;
    if (!record) return carriageReturn;
    const split = record.indexOf("||");
    if (split < 0) return `${record}${carriageReturn}`;
    const terminated = record.endsWith("|");
    const shell = JSON.parse(record.slice(0, split));
    const body = JSON.parse(record.slice(split + 2, terminated ? -1 : undefined));
    return `${JSON.stringify(stableJson(shell))}||${JSON.stringify(stableJson(body))}${terminated ? "|" : ""}${carriageReturn}`;
  }).join("\n");
  return crypto.createHash("sha256").update(canonical).digest("hex");
}

async function runAction(name, eda, args = {}, ClockDate = FixedDate) {
  const source = fs.readFileSync(path.join(ACTION_DIR, `${name}.js`), "utf8");
  if (name === "export_connectivity" && !args.artifact_path) args = {...args, artifact_path:"D:/PCB/local/eda-snapshots/test.netlist"};
  return new AsyncFunction("eda", "__CLI__", "Date", source)(eda, {args}, ClockDate);
}

const TARGET = Object.freeze({
  pcb_uuid: "pcb-target",
  expected_document_uuid: "pcb-target",
  expected_project_uuid: "project-target"
});

function pad(id, number = "1", net = "GND") {
  return {
    getState_PrimitiveId: () => id,
    getState_ParentComponentPrimitiveId:()=>"component-1",
    getState_PadNumber: () => number,
    getState_Net: () => net,
    getState_PadType:()=>0,getState_Pad:()=>["RECT",20,20],getState_Hole:()=>null,
    getState_Metallization:()=>false,getState_SpecialPad:()=>undefined,
    getState_X: () => 10,
    getState_Y: () => 20,
    getState_Layer: () => 1
  };
}

function component(id, pads) {
  return {
    getState_PrimitiveId: () => id,
    getState_Designator: () => "U1",
    getState_UniqueId:()=>"unique-1",
    getState_Component:()=>({uuid:{uuid:"device-1"},libraryUuid:"device-library"}),
    getState_Footprint: () => ({uuid: "footprint-1"}),
    getState_X: () => 10,
    getState_Y: () => 20,
    getState_Layer: () => 1,
    getState_Rotation: () => 90,
    getAllPins: async () => pads
  };
}

function makeApi(options = {}) {
  const calls = {document: 0, project: 0, boards: 0, netlist: 0, netlistSave: 0, savedFiles:{}, components: 0, layers: 0, ratlines:0, freshDrc: 0, cachedDrc: 0};
  const state = {
    focus: {uuid: TARGET.pcb_uuid, parentProjectUuid: TARGET.expected_project_uuid, documentType: 3},
    boards: [{name: "Test Board", parentProjectUuid: TARGET.expected_project_uuid,
      pcb: {uuid: TARGET.pcb_uuid, name: "PCB"},
      schematic: {uuid: "sch-target", name: "SCH", page: [{uuid: "sch-page-1", name: "P1"}]}}],
    project: {uuid: TARGET.expected_project_uuid, friendlyName: "Test Project"},
    documentSource:JSON.stringify({type:"DOCHEAD",ticket:1,id:"0123456789abcdef"})+"||"+JSON.stringify({uuid:TARGET.pcb_uuid,docType:"PCB",updateTime:1,client:"test",version:"test"})+"|\n"+JSON.stringify({type:"NET",ticket:2,id:"fedcba9876543210"})+"||{}|",
    components: [component("component-1", [pad("physical-a", "1"), pad("physical-b", "1"), pad("physical-c", "2", "VCC")])],
    standalonePads:[],
    ratlines:[],
    drc: {state: "passed", totalCount: 0, failedItems: 0, violations: [], checkedAt: NOW + 1},
    drift: () => { state.focus = {...state.focus, uuid: "unrelated-document"}; }
  };
  const api = {
    sys_Environment: {
      getEditorCurrentVersion: () => "4.1.100",
      isClient: () => true,
      isJLCEDAProEdition: () => true,
      isOnlineMode:()=>false,isHalfOfflineMode:()=>false,isOfflineMode:()=>true,getUserInfo:()=>({uuid:"user-id"})
    },
    dmt_SelectControl: {getCurrentDocumentInfo: async () => { calls.document++; return {...state.focus}; }},
    dmt_Project: {
      getCurrentProjectInfo: async () => { calls.project++; return state.project ? {...state.project} : undefined; },
      openProject: async uuid => { calls.openProject = (calls.openProject || 0) + 1; state.project = {uuid}; return true; },
      waitForReady: async uuid => uuid === state.project?.uuid
    },
    dmt_Board: {getAllBoardsInfo: async () => { calls.boards++; return state.boards; }},
    dmt_Team:{getAllTeamsInfo:async()=>[{name:"个人",uuid:"private-team"},{name:"other",uuid:"private-other"}]},
    dmt_Schematic: {getAllSchematicsInfo:async()=>[{uuid:"sch-target",name:"SCH",parentProjectUuid:TARGET.expected_project_uuid,page:[{uuid:"sch-page-1",name:"P1"}]}]},
    dmt_Pcb: {getAllPcbsInfo:async()=>[{uuid:TARGET.pcb_uuid,name:"PCB",parentProjectUuid:TARGET.expected_project_uuid,parentBoardName:"Test Board"}]},
    dmt_EditorControl: {openDocument:async id=>{calls.opened=id;return 'tab-pcb';},activateDocument:async id=>id==='tab-pcb',waitForDocumentReady:async id=>id==='tab-pcb'},
    sys_FileManager:{getDocumentSource:async()=>state.documentSource},
    sys_FileSystem:{saveFileToFileSystem:async(path,file)=>{calls.netlistSave++;calls.savedFiles[path]=new Uint8Array(await file.arrayBuffer());return true;}},
    sys_Math:{rotate:(points,angle,cx,cy)=>points.map(point=>({...point}))},
    pcb_ManufactureData: {getNetlistFile: async () => {
      calls.netlist++;
      return {name:"pcb.net",size:2,arrayBuffer:async()=>new TextEncoder().encode("{}").buffer};
    }},
    sch_ManufactureData: {getNetlistFile: async () => {
      calls.netlist++;
      return {name:"sch.net",size:2,arrayBuffer:async()=>new TextEncoder().encode("{}").buffer};
    }},
    pcb_PrimitiveComponent: {getAll: async () => { calls.components++; return state.components; }},
    pcb_PrimitivePad:{getAll:async()=>state.standalonePads},
    sch_PrimitiveComponent:{getAll:async()=>[]},
    pcb_Layer: {getAllLayers: async () => { calls.layers++; return [{id: 1, type: "TOP"}]; }},
    pcb_PrimitivePour: {getAll:async()=>[]},
    pcb_PrimitivePoured: {getAll:async()=>[]},
    pcb_Document: {
      startAutoLayout:async()=>({jobId:"layout-job"}),
      getRatlines:async({cursor,limit})=>{calls.ratlines++;const start=cursor?Number(cursor):0;const items=state.ratlines.slice(start,start+limit);const next=start+items.length;return {items,hasMore:next<state.ratlines.length,...(next<state.ratlines.length?{nextCursor:String(next)}:{})};},
      beginCommandGroup:async()=>({groupId:"group-1"}),
      commitCommandGroup:async()=>true,
      rollbackCommandGroup:async()=>true
    },
    pcb_Drc: {
      checkDetailed: async () => { calls.freshDrc++; return state.drc; },
      getDrcResult: async () => { calls.cachedDrc++; return state.drc; }
    }
  };
  Object.assign(state, options.state || {});
  return {api, calls, state};
}

function noCanvasReads(calls) {
  assert.equal(calls.netlist, 0);
  assert.equal(calls.components, 0);
  assert.equal(calls.layers, 0);
  assert.equal(calls.freshDrc, 0);
  assert.equal(calls.cachedDrc, 0);
}

test("inspect_environment reports observed capability without inventing a board pass", async () => {
  const {api} = makeApi();
  api.lib_LibrariesList={getSystemLibraryUuid:async()=>"system-lib",getProjectLibraryUuid:async()=>"project-lib",
    getPersonalLibraryUuid:async()=>"personal-lib"};
  const result = await runAction("inspect_environment", api, TARGET);
  assert.equal(result.ok, true);
  assert.equal(result.version, "4.1.100");
  assert.equal(result.current_document.uuid, TARGET.pcb_uuid);
  assert.deepEqual(result.runtime_mode,{online:false,half_offline:false,offline:true,status:"observed",user_info_available:true,
    team_count:2,personal_team_count:1});
  assert.equal(result.capabilities["pcb_Drc.checkDetailed"], true);
  assert.equal(result.capabilities["pcb_Document.startAutoLayout"], true);
  assert.equal(result.capabilities["pcb_Document.save"], false);
  assert.equal(result.capabilities["pcb_PrimitivePad.getAll"], true);
  assert.equal(result.capabilities["lib_Device.create"], false);
  assert.equal(result.capabilities["sch_PrimitiveComponent.modify"], false);
  assert.equal(result.capabilities["sch_SourcePrimitiveComponent.update"],false);
  assert.equal(result.capabilities["sys_FileManager.getDeviceFileByDeviceUuid"], false);
  assert.equal(result.capabilities["sys_Math.rotate"], true);
  assert.deepEqual(result.library_ids,{system:"system-lib",project:"project-lib",personal:"personal-lib"});
  assert.equal(result.native_check_passed, undefined);
});

test("inspect_environment reports native project save method presence without calling it", async () => {
  const {api}=makeApi();let saveCalls=0;
  api.pcb_Document.save=async()=>{saveCalls++;return true;};
  const result=await runAction("inspect_environment",api,TARGET);
  assert.equal(result.capabilities["pcb_Document.save"],true);
  assert.equal(saveCalls,0);
});

test("independent reopen verification checks exact enabled copper layers before and after save",async()=>{
  const f=makeApi();
  const projectUuid="a".repeat(64),pcbUuid="b".repeat(16),sourcePcbUuid="c".repeat(16);
  const sourceSchUuid="d".repeat(16),layoutSchUuid="e".repeat(16);
  f.state.project={uuid:projectUuid};
  f.state.boards=[
    {name:"Source",parentProjectUuid:projectUuid,pcb:{uuid:sourcePcbUuid},schematic:{uuid:sourceSchUuid}},
    {name:"Layout",parentProjectUuid:projectUuid,pcb:{uuid:pcbUuid},schematic:{uuid:layoutSchUuid}},
  ];
  f.state.focus={uuid:sourcePcbUuid,parentProjectUuid:projectUuid,documentType:3};
  f.api.dmt_EditorControl={
    openDocument:async uuid=>uuid===pcbUuid?"layout-tab":undefined,
    activateDocument:async tab=>{if(tab!=="layout-tab")return false;f.state.focus={uuid:pcbUuid,parentProjectUuid:projectUuid,documentType:3};return true;},
    waitForDocumentReady:async tab=>tab==="layout-tab"
  };
  f.api.pcb_Layer={getAllLayers:async()=>[
    {id:1,type:"SIGNAL",layerStatus:1},{id:2,type:"SIGNAL",layerStatus:1},
    {id:15,type:"SIGNAL",layerStatus:1},{id:16,type:"SIGNAL",layerStatus:1},
  ]};
  f.api.pcb_PrimitiveLine={getAll:async()=>[]};
  f.api.pcb_PrimitiveVia={getAll:async()=>[]};
  f.api.pcb_PrimitivePolyline={getAll:async()=>[]};
  f.api.pcb_PrimitiveComponent.modify=async()=>true;
  let saveCalls=0;
  f.api.pcb_Document.save=async()=>{saveCalls++;return true;};
  const validation={ok:true,comparison_status:"pass",counts:{expected_components:34,live_pcb_components:34,
    native_pcb_components:34,live_physical_pads:219,schematic_pin_entries:202,explicit_no_connect_pins:1},
    schematic_connectivity_signature:{sha256:"f".repeat(64)},device_footprint_pairs:[],
    schematic_to_live_pcb:{},native_pcb_to_live_physical_padnet:{},
    schematic_native_netlist:{sha256:"a".repeat(64)},pcb_native_netlist:{sha256:"b".repeat(64)}};
  const previous=global.__SCHEMATIC_IMPORT_VALIDATION__;
  global.__SCHEMATIC_IMPORT_VALIDATION__={validateImportedBoard:async()=>validation};
  const args={expected_project_uuid:projectUuid,expected_document_uuid:pcbUuid,pcb_uuid:pcbUuid,
    source_board_name:"Source",source_pcb_uuid:sourcePcbUuid,source_schematic_uuid:sourceSchUuid,
    layout_board_name:"Layout",layout_schematic_uuid:layoutSchUuid,expected_enabled_signal_layer_ids:[1,2,15,16]};
  try{
    const result=await runAction("verify_imported_board",f.api,args);
    assert.equal(result.ok,true,JSON.stringify(result));
    assert.equal(result.comparison_status,"pass");
    assert.deepEqual(result.enabled_signal_layer_ids,[1,2,15,16]);
    assert.equal(result.expected_enabled_signal_layer_ids_matched,true);
    assert.equal(saveCalls,1);
    const mismatch=await runAction("verify_imported_board",f.api,{...args,expected_enabled_signal_layer_ids:[1,2]});
    assert.equal(mismatch.status,"layer_mismatch");
    assert.deepEqual(mismatch.enabled_signal_layer_ids,[1,2,15,16]);
    assert.equal(saveCalls,1);
  }finally{
    if(previous===undefined)delete global.__SCHEMATIC_IMPORT_VALIDATION__;
    else global.__SCHEMATIC_IMPORT_VALIDATION__=previous;
  }
});

test("outline verification binds one exact native polygon to the requested target",async()=>{
  const f=makeApi();
  const projectUuid="a".repeat(32),pcbUuid="b".repeat(16);
  f.state.project={uuid:projectUuid};
  f.state.focus={uuid:pcbUuid,parentProjectUuid:projectUuid,documentType:3};
  f.state.boards=[{name:"Target",parentProjectUuid:projectUuid,pcb:{uuid:pcbUuid},
    schematic:{uuid:"c".repeat(16)}}];
  f.state.documentSource=JSON.stringify({type:"DOCHEAD",ticket:1,id:"source"})+"||"+
    JSON.stringify({uuid:pcbUuid,docType:"PCB"})+"|\n";
  const points=[[0,0],[400,0],[400,600],[0,600],[0,0]];
  const reversedRing=[400,600,"L",0,600,0,0,400,0,400,600];
  let nativeSource=reversedRing;
  f.api.pcb_PrimitivePolyline={getAll:async()=>[{
    getState_Layer:()=>11,getState_PrimitiveId:()=>"f".repeat(16),
    getState_LineWidth:()=>0.1,getState_Polygon:()=>({getSource:()=>nativeSource})
  }]};
  const args={expected_project_uuid:projectUuid,expected_document_uuid:pcbUuid,pcb_uuid:pcbUuid,
    outline_primitive_id:"f".repeat(16),
    outline_points_mil:points,outline_width_mil:0.1};

  const result=await runAction("verify_board_outline",f.api,args);

  assert.equal(result.ok,true,JSON.stringify(result));
  assert.equal(result.status,"observed");
  assert.equal(result.outline_matches_expected,true);
  assert.equal(result.outline_primitive_id,"f".repeat(16));
  assert.deepEqual(result.vertex_match,{offset:2,direction:1});
  assert.match(result.source_document_sha256,/^[0-9a-f]{64}$/);
  const mismatch=await runAction("verify_board_outline",f.api,{...args,outline_primitive_id:"e".repeat(16)});
  assert.equal(mismatch.status,"comparison_failed");
  for (const openSource of [reversedRing.slice(0,-2), [...reversedRing.slice(0,-1),600+1e-9]]) {
    nativeSource=openSource;
    const open=await runAction("verify_board_outline",f.api,args);
    assert.equal(open.ok,false);
    assert.equal(open.status,"comparison_failed");
    assert.match(open.reason,/closed/i);
  }
});

test("target mounting-hole capture reads only four literal mechanical pad records",async()=>{
  const f=makeApi();
  const projectUuid="a".repeat(64),pcbUuid="b".repeat(16),schematicUuid="c".repeat(16);
  f.state.project={uuid:projectUuid};
  f.state.focus={uuid:pcbUuid,parentProjectUuid:projectUuid,documentType:3};
  f.state.documentSource=JSON.stringify({type:"DOCHEAD",id:"source"})+"||"+
    JSON.stringify({uuid:pcbUuid,docType:"PCB"})+"|\n"+
    Array.from({length:4},(_,index)=>JSON.stringify({type:"PAD",ticket:index+1,id:`pad-MH${index+1}`})+"||"+
      JSON.stringify({hole:{holeType:"ROUND",width:108.2677,height:108.2677,cornerRadius:0}})+"|").join("\n");
  f.state.boards=[{name:"Layout",parentProjectUuid:projectUuid,pcb:{uuid:pcbUuid},schematic:{uuid:schematicUuid}}];
  f.api.lib_LibrariesList={getProjectLibraryUuid:async()=>"project",getSystemLibraryUuid:async()=>"system-library"};
  f.api.lib_Footprint={getDocumentSource:async(uuid,library)=>{
    assert.equal(uuid,"f".repeat(32));assert.equal(library,"project");
    return JSON.stringify({type:"DOCHEAD",ticket:1})+"||"+
      JSON.stringify({docType:"FOOTPRINT",uuid:"f".repeat(32)})+"|\n"+
      JSON.stringify({type:"PAD",ticket:2,id:"pad-native"})+"||"+
      JSON.stringify({num:"",hole:{holeType:"ROUND",width:108.2677,height:108.2677}})+"|";
  }};
  let ordinaryCoordinatesRead=0;
  f.state.components=[...Array.from({length:4},(_,index)=>{
    const designator=`MH${index+1}`,centerX=100+index,centerY=200+index;
    const physicalPad={
      getState_PrimitiveId:()=>`component-${designator}-pad-native`,getState_X:()=>centerX,getState_Y:()=>centerY,
      getState_Hole:()=>["ROUND",10.82677,10.82677],getState_PadNumber:()=>"",
      getState_PadType:()=>0,getState_Metallization:()=>false,getState_Layer:()=>1,getState_Net:()=>null
    };
    return {getState_Designator:()=>designator,getState_PrimitiveId:()=>`component-${designator}`,
      getState_Footprint:()=>({uuid:"f".repeat(32),libraryUuid:"project"}),
      getAllPins:async()=>[physicalPad]};
  }),{
    getState_Designator:()=>"U1",getState_PrimitiveId:()=>"ordinary-component",
    getState_X:()=>{ordinaryCoordinatesRead++;throw new Error("ordinary component position must not be read");},
    getState_Y:()=>{ordinaryCoordinatesRead++;throw new Error("ordinary component position must not be read");}
  }];
  const result=await runAction("capture_target_mounting_holes",f.api,{
    expected_project_uuid:projectUuid,expected_document_uuid:pcbUuid,pcb_uuid:pcbUuid,
    board_name:"Layout",schematic_uuid:schematicUuid
  });
  assert.equal(result.ok,true,JSON.stringify(result));
  assert.equal(result.units,"mil");
  assert.equal(result.footprint_uuid,"f".repeat(32));
  assert.equal(typeof result.footprint_source_sha256,"string");
  assert.equal(result.mechanical_features[0].hole_units,"mil");
  assert.equal(result.mechanical_features[0].api_hole_getter_scale_to_native,10);
  assert.deepEqual(result.mechanical_features[0].hole,["ROUND",108.2677,108.2677]);
  assert.deepEqual(result.mechanical_features.map(row=>row.designator),["MH1","MH2","MH3","MH4"]);
  assert.deepEqual(result.mechanical_features.map(row=>row.x),[100,101,102,103]);
  assert.equal(result.component_pose_data_returned,false);
  assert.equal(result.route_geometry_read,false);
  assert.equal(ordinaryCoordinatesRead,0);
});

test("inspect_environment preserves partial runtime mode evidence when an API getter throws", async () => {
  const {api} = makeApi();
  api.sys_Environment.isOnlineMode = () => { throw new TypeError("mode unavailable"); };
  api.sys_Environment.isHalfOfflineMode = undefined;
  api.sys_Environment.getUserInfo = () => { throw new TypeError("user context unavailable"); };

  const result = await runAction("inspect_environment", api, {});

  assert.equal(result.ok, true);
  assert.deepEqual(result.runtime_mode,{online:null,half_offline:null,offline:true,status:"partial",
    user_info_available:null,team_count:2,personal_team_count:1});
});

test("inspect_environment preserves unknown user context when the getter returns no value", async () => {
  const {api} = makeApi();
  api.sys_Environment.getUserInfo = () => undefined;

  const result = await runAction("inspect_environment", api, {});

  assert.equal(result.ok, true);
  assert.equal(result.runtime_mode.user_info_available, null);
});

test("inspect_environment reports Device-library and schematic-modification method presence only", async () => {
  const {api} = makeApi();
  api.lib_Device = {get: async () => undefined, create: async () => undefined, delete: async () => undefined};
  api.lib_LibrariesList={getProjectLibraryUuid:async()=>"f".repeat(32),getSystemLibraryUuid:async()=>"1".repeat(32),getPersonalLibraryUuid:async()=>"2".repeat(32)};
  api.lib_Symbol = {get: async () => undefined};
  api.sch_PrimitiveComponent.modify = async () => undefined;
  api.sch_SourcePrimitiveComponent={get:async()=>undefined,update:async()=>undefined,replace:async()=>undefined};

  const result = await runAction("inspect_environment", api, TARGET);

  assert.equal(result.ok, true);
  assert.equal(result.read_only, true);
  assert.equal(result.capabilities["lib_Device.get"], true);
  assert.equal(result.capabilities["lib_Device.create"], true);
  assert.equal(result.capabilities["lib_Device.delete"], true);
  assert.equal(result.capabilities["lib_LibrariesList.getPersonalLibraryUuid"],true);
  assert.equal(result.capabilities["lib_Symbol.get"], true);
  assert.equal(result.capabilities["sch_PrimitiveComponent.modify"], true);
  assert.equal(result.capabilities["sch_SourcePrimitiveComponent.update"],true);
  assert.equal(result.capabilities["sch_SourcePrimitiveComponent.replace"],true);
  assert.deepEqual(result.library_ids,{system:"1".repeat(32),project:"f".repeat(32),personal:"2".repeat(32)});
  assert.equal(result.native_check_passed, undefined);
});

test("component library audit resolves an optional exact Symbol UUID", async () => {
  const projectUuid="a".repeat(32),pcbUuid="b".repeat(16);
  const deviceUuid="c".repeat(32),footprintUuid="d".repeat(32),symbolUuid="e".repeat(32);
  const projectLibraryUuid="f".repeat(32),personalLibraryUuid="2".repeat(32),systemLibraryUuid="1".repeat(32);
  const symbolLookups=[];
  const api={
    dmt_Project:{getCurrentProjectInfo:async()=>({uuid:projectUuid})},
    dmt_SelectControl:{getCurrentDocumentInfo:async()=>({uuid:pcbUuid,parentProjectUuid:projectUuid,documentType:3})},
    dmt_Board:{getAllBoardsInfo:async()=>[{name:"Test Board",parentProjectUuid:projectUuid,
      pcb:{uuid:pcbUuid},schematic:{uuid:"2".repeat(16)}}]},
    lib_LibrariesList:{getProjectLibraryUuid:async()=>projectLibraryUuid,getPersonalLibraryUuid:async()=>personalLibraryUuid,
      getSystemLibraryUuid:async()=>systemLibraryUuid},
    lib_Device:{get:async()=>undefined},
    lib_Footprint:{get:async(uuid,libraryUuid)=>uuid===footprintUuid?{uuid,libraryUuid,name:"RPI footprint"}:undefined},
    lib_Symbol:{get:async(uuid,libraryUuid)=>{
      symbolLookups.push([uuid,libraryUuid??null]);
      return uuid===symbolUuid&&libraryUuid===projectLibraryUuid?{uuid,libraryUuid,name:"RPI symbol"}:undefined;
    }}
  };

  const result=await runAction("verify_component_library_bindings",api,{
    expected_project_uuid:projectUuid,expected_document_uuid:pcbUuid,pcb_uuid:pcbUuid,
    pairs:[{device_uuid:deviceUuid,footprint_uuid:footprintUuid,symbol_uuid:symbolUuid}]
  });

  assert.equal(result.ok,true);
  assert.equal(result.resolved_pairs[0].device_found,false);
  assert.equal(result.resolved_pairs[0].footprint_found,true);
  assert.equal(result.resolved_pairs[0].symbol_found,true);
  assert.equal(result.resolved_pairs[0].symbol_name,"RPI symbol");
  assert.deepEqual(symbolLookups,[[symbolUuid,null],[symbolUuid,projectLibraryUuid]]);
});

function libraryBindingFixture(){
  const ids={project:"a".repeat(32),pcb:"b".repeat(16),device:"c".repeat(32),footprint:"d".repeat(32),
    symbol:"e".repeat(32),projectLibrary:"f".repeat(32),personal:"2".repeat(32),system:"1".repeat(32),owner:"9".repeat(32)};
  const state={project:{uuid:ids.project},focus:{uuid:ids.pcb,parentProjectUuid:ids.project,documentType:3},
    boards:[{name:"Audit fixture",parentProjectUuid:ids.project,pcb:{uuid:ids.pcb}}]};
  const requests={device:[],footprint:[],symbol:[]};
  const handlers={device:async()=>undefined,footprint:async uuid=>({uuid}),symbol:async uuid=>({uuid})};
  const api={
    dmt_Project:{getCurrentProjectInfo:async()=>state.project},
    dmt_SelectControl:{getCurrentDocumentInfo:async()=>state.focus},
    dmt_Board:{getAllBoardsInfo:async()=>state.boards},
    lib_LibrariesList:{getProjectLibraryUuid:async()=>ids.projectLibrary,
      getPersonalLibraryUuid:async()=>ids.personal,getSystemLibraryUuid:async()=>ids.system}
  };
  for(const [kind,group] of [["device","lib_Device"],["footprint","lib_Footprint"],["symbol","lib_Symbol"]])
    api[group]={get:async(...args)=>{requests[kind].push(args);return handlers[kind](...args);}};
  const args={expected_project_uuid:ids.project,expected_document_uuid:ids.pcb,pcb_uuid:ids.pcb,
    pairs:[{device_uuid:ids.device,footprint_uuid:ids.footprint}]};
  return {ids,state,requests,handlers,api,args};
}

test("component library audit tries the declared Device owner first and records exact identity",async()=>{
  const f=libraryBindingFixture();
  f.args.pairs[0].device_library_uuid=f.ids.owner;
  f.handlers.device=async(uuid,owner)=>({uuid,libraryUuid:owner,name:"Exact fixture device",
    association:{footprintUuid:f.ids.footprint}});
  const result=await runAction("verify_component_library_bindings",f.api,f.args);
  assert.equal(result.ok,true);
  assert.deepEqual(f.requests.device,[[f.ids.device,f.ids.owner]]);
  const row=result.resolved_pairs[0];
  assert.equal(row.device_found,true);
  assert.equal(row.requested_device_library_uuid,f.ids.owner);
  assert.equal(row.device_library_uuid,f.ids.owner);
  assert.equal(row.requested_footprint_is_device_bound,true);
  assert.deepEqual(row.device_lookup_attempts,[{requested_library_uuid:f.ids.owner,
    requested_owner_library_uuid:f.ids.owner,found:true,uuid_matches_requested:true,
    owner_matches_requested:true,returned_uuid:f.ids.device,returned_library_uuid:f.ids.owner}]);
});

test("component library audit rejects invalid optional owner keys before library calls",async()=>{
  for(const field of ["device_library_uuid","footprint_library_uuid","symbol_library_uuid"])
    for(const value of [null,42,"not-a-library","",{}]){
      const f=libraryBindingFixture();f.args.pairs[0][field]=value;
      const result=await runAction("verify_component_library_bindings",f.api,f.args);
      assert.equal(result.status,"rejected",`${field}: ${JSON.stringify(value)}`);
      assert.deepEqual(f.requests,{device:[],footprint:[],symbol:[]});
    }
});

test("component library audit never promotes a final wrong-UUID Device response",async()=>{
  const f=libraryBindingFixture(),wrongUuid="8".repeat(32);
  f.handlers.device=async(_uuid,owner)=>({uuid:wrongUuid,libraryUuid:owner,
    association:{footprintUuid:f.ids.footprint}});
  const result=await runAction("verify_component_library_bindings",f.api,f.args);
  const row=result.resolved_pairs[0];
  assert.equal(result.ok,true);
  assert.equal(row.device_found,false);
  assert.equal(row.device_library_uuid,null);
  assert.equal(row.requested_footprint_is_device_bound,false);
  assert.deepEqual(f.requests.device,[[f.ids.device],[f.ids.device,f.ids.projectLibrary],
    [f.ids.device,f.ids.personal],[f.ids.device,f.ids.system]]);
  assert.equal(row.device_lookup_attempts.length,4);
  assert.ok(row.device_lookup_attempts.every(attempt=>attempt.found===false&&attempt.uuid_matches_requested===false));
  assert.equal(row.device_lookup_attempts.at(-1).returned_uuid,wrongUuid);
});

test("component library audit deduplicates explicit and fallback Device lookup owners",async()=>{
  const f=libraryBindingFixture();
  f.args.pairs[0].device_library_uuid=f.ids.owner;
  f.api.lib_LibrariesList={getProjectLibraryUuid:async()=>f.ids.owner,
    getPersonalLibraryUuid:async()=>f.ids.owner,getSystemLibraryUuid:async()=>f.ids.owner};
  const result=await runAction("verify_component_library_bindings",f.api,f.args);
  assert.equal(result.resolved_pairs[0].device_found,false);
  assert.deepEqual(f.requests.device,[[f.ids.device,f.ids.owner],[f.ids.device]]);
  assert.deepEqual(result.resolved_pairs[0].device_lookup_attempts.map(item=>item.requested_library_uuid),[f.ids.owner,null]);
});

test("component library audit keeps an explicit Device owner binding across fallback selectors",async()=>{
  const f=libraryBindingFixture();
  f.args.pairs[0].device_library_uuid=f.ids.owner;
  f.handlers.device=async(uuid,selector)=>({uuid,
    libraryUuid:selector===f.ids.projectLibrary?f.ids.owner:f.ids.personal});
  const result=await runAction("verify_component_library_bindings",f.api,f.args);
  const row=result.resolved_pairs[0];
  assert.equal(row.device_found,true);
  assert.equal(row.device_library_uuid,f.ids.owner);
  assert.deepEqual(f.requests.device,[[f.ids.device,f.ids.owner],[f.ids.device],[f.ids.device,f.ids.projectLibrary]]);
  assert.deepEqual(row.device_lookup_attempts.map(item=>item.owner_matches_requested),[false,false,true]);
  assert.deepEqual(row.device_lookup_attempts.map(item=>item.found),[false,false,true]);
});

test("component library audit rejects wrong or absent declared Device owner on every fallback",async()=>{
  for(const returnedOwner of ["8".repeat(32),undefined]){
    const f=libraryBindingFixture();f.args.pairs[0].device_library_uuid=f.ids.owner;
    f.handlers.device=async uuid=>({uuid,libraryUuid:returnedOwner,association:{footprintUuid:f.ids.footprint}});
    const result=await runAction("verify_component_library_bindings",f.api,f.args);
    const row=result.resolved_pairs[0];
    assert.equal(row.device_found,false);
    assert.equal(row.requested_footprint_is_device_bound,false);
    assert.ok(row.device_lookup_attempts.every(item=>item.uuid_matches_requested&&item.owner_matches_requested===false&&!item.found));
    assert.equal(row.device_lookup_attempts.at(-1).returned_library_uuid,returnedOwner??null);
  }
});

test("component library audit treats project as a lookup selector rather than a returned owner UUID",async()=>{
  const f=libraryBindingFixture();f.args.pairs[0].device_library_uuid="project";
  f.handlers.device=async uuid=>({uuid,libraryUuid:f.ids.owner});
  const result=await runAction("verify_component_library_bindings",f.api,f.args);
  const row=result.resolved_pairs[0];
  assert.equal(row.device_found,true);
  assert.equal(row.device_library_uuid,f.ids.owner);
  assert.deepEqual(f.requests.device,[[f.ids.device,"project"]]);
  assert.equal(row.device_lookup_attempts[0].owner_matches_requested,null);
});

test("component library audit records thrown Device lookups and does not retain stale responses",async()=>{
  const f=libraryBindingFixture();f.args.pairs[0].device_library_uuid=f.ids.owner;
  f.handlers.device=async(uuid,selector)=>{
    if(selector===f.ids.owner){const error=new Error("sensitive fixture detail");error.code="E_LOOKUP";throw error;}
    if(selector===undefined)return {uuid:"8".repeat(32),libraryUuid:f.ids.owner};
    return selector===f.ids.projectLibrary?{uuid,libraryUuid:f.ids.owner}:undefined;
  };
  const result=await runAction("verify_component_library_bindings",f.api,f.args);
  const row=result.resolved_pairs[0];
  assert.equal(row.device_found,true);
  assert.deepEqual(row.device_lookup_errors,[{library_uuid:f.ids.owner,name:"Error",code:"E_LOOKUP"}]);
  assert.deepEqual(row.device_lookup_attempts.map(item=>item.found),[false,false,true]);
  assert.equal(row.device_lookup_attempts[0].returned_uuid,null);
  assert.equal(JSON.stringify(result).includes("sensitive fixture detail"),false);
});

test("component library audit preserves legacy no-owner UUID resolution and call order",async()=>{
  for(const defaultFound of [true,false]){
    const f=libraryBindingFixture();
    f.handlers.device=async(uuid,selector)=>
      (defaultFound&&selector===undefined)||(!defaultFound&&selector===f.ids.system)?{uuid}:undefined;
    const result=await runAction("verify_component_library_bindings",f.api,f.args);
    const row=result.resolved_pairs[0];
    assert.equal(row.device_found,true);
    assert.equal(row.device_library_uuid,null);
    assert.equal(row.requested_device_library_uuid,null);
    assert.deepEqual(f.requests.device,defaultFound?[[f.ids.device]]:[[f.ids.device],
      [f.ids.device,f.ids.projectLibrary],[f.ids.device,f.ids.personal],[f.ids.device,f.ids.system]]);
    assert.ok(row.device_lookup_attempts.every(item=>item.owner_matches_requested===null));
  }
});

test("component library audit requires exact declared Footprint and Symbol owner namespaces",async()=>{
  for(const kind of ["footprint","symbol"])
    for(const mismatch of ["uuid","owner","missing-owner"]){
      const f=libraryBindingFixture(),uuid=f.ids[kind];
      if(kind==="symbol")f.args.pairs[0].symbol_uuid=uuid;
      f.args.pairs[0][`${kind}_library_uuid`]=f.ids.owner;
      f.handlers[kind]=async()=>({uuid:mismatch==="uuid"?"8".repeat(32):uuid,
        libraryUuid:mismatch==="missing-owner"?undefined:mismatch==="owner"?f.ids.personal:f.ids.owner});
      const result=await runAction("verify_component_library_bindings",f.api,f.args);
      const row=result.resolved_pairs[0];
      assert.equal(row[`${kind}_found`],false,`${kind}/${mismatch}`);
      assert.equal(row[`${kind}_library_uuid`],null);
      assert.ok(row[`${kind}_lookup_attempts`].every(item=>!item.found));
      assert.equal(row[`${kind}_lookup_attempts`][0].requested_library_uuid,f.ids.owner);
    }
});

test("component library audit resolves exact Footprint and Symbol owners through fallback selectors",async()=>{
  for(const kind of ["footprint","symbol"]){
    const f=libraryBindingFixture(),uuid=f.ids[kind];
    if(kind==="symbol")f.args.pairs[0].symbol_uuid=uuid;
    f.args.pairs[0][`${kind}_library_uuid`]=f.ids.owner;
    f.handlers[kind]=async(requested,selector)=>({uuid:requested,
      libraryUuid:selector===f.ids.projectLibrary?f.ids.owner:f.ids.personal});
    const result=await runAction("verify_component_library_bindings",f.api,f.args);
    const row=result.resolved_pairs[0];
    assert.equal(row[`${kind}_found`],true);
    assert.equal(row[`${kind}_library_uuid`],f.ids.owner);
    assert.deepEqual(f.requests[kind],[[uuid,f.ids.owner],[uuid,f.ids.projectLibrary]]);
    assert.deepEqual(row[`${kind}_lookup_attempts`].map(item=>item.owner_matches_requested),[false,true]);
  }
});

function libraryAssociationFixture(associationForIds){
  const f=libraryBindingFixture();
  f.args.pairs[0].device_library_uuid=f.ids.personal;
  f.args.pairs[0].footprint_library_uuid=f.ids.owner;
  f.handlers.device=async uuid=>({uuid,libraryUuid:f.ids.personal,association:associationForIds(f.ids)});
  f.handlers.footprint=async uuid=>({uuid,libraryUuid:f.ids.owner});
  return f;
}

test("component library audit rejects a different owner in Device footprint associations",async()=>{
  const f=libraryAssociationFixture(ids=>({footprints:[{uuid:ids.footprint,libraryUuid:ids.system,isPrimary:true}]}));
  const result=await runAction("verify_component_library_bindings",f.api,f.args);
  const row=result.resolved_pairs[0];
  assert.equal(result.ok,true);
  assert.equal(row.device_found,true);
  assert.equal(row.footprint_found,true);
  assert.equal(row.requested_footprint_is_device_bound,false);
  assert.equal(row.associated_footprints[0].libraryUuid,f.ids.system);
});

test("component library audit rejects a different owner in legacy Device footprint associations",async()=>{
  const f=libraryAssociationFixture(ids=>({footprint:{uuid:ids.footprint,libraryUuid:ids.system}}));
  const result=await runAction("verify_component_library_bindings",f.api,f.args);
  const row=result.resolved_pairs[0];
  assert.equal(result.ok,true);
  assert.equal(row.device_found,true);
  assert.equal(row.footprint_found,true);
  assert.equal(row.requested_footprint_is_device_bound,false);
  assert.equal(row.associated_footprints[0].libraryUuid,f.ids.system);
});

test("component library audit does not equate missing or project association owners to an explicit owner",async()=>{
  for(const format of ["array","legacy","uuid-only"])
    for(const owner of [undefined,"project"]){
      const f=libraryAssociationFixture(ids=>format==="array"?
        {footprints:[{uuid:ids.footprint,libraryUuid:owner}]}:format==="legacy"?
        {footprint:{uuid:ids.footprint,libraryUuid:owner}}:{footprintUuid:ids.footprint});
      const result=await runAction("verify_component_library_bindings",f.api,f.args);
      const row=result.resolved_pairs[0];
      assert.equal(result.ok,true);
      assert.equal(row.device_found,true,`${format}/${owner}`);
      assert.equal(row.footprint_found,true,`${format}/${owner}`);
      assert.equal(row.requested_footprint_is_device_bound,false,`${format}/${owner}`);
    }
});

test("component library audit accepts an exact declared Footprint association owner",async()=>{
  for(const format of ["array","legacy"]){
    const f=libraryAssociationFixture(ids=>format==="array"?
      {footprints:[{uuid:ids.footprint,libraryUuid:ids.owner,isPrimary:true}]}:
      {footprint:{uuid:ids.footprint,libraryUuid:ids.owner}});
    const result=await runAction("verify_component_library_bindings",f.api,f.args);
    const row=result.resolved_pairs[0];
    assert.equal(result.ok,true);
    assert.equal(row.device_found,true,format);
    assert.equal(row.footprint_found,true,format);
    assert.equal(row.requested_footprint_is_device_bound,true,format);
  }
});

test("component library audit preserves UUID-only association checks without an explicit owner",async()=>{
  for(const requestedOwner of [undefined,"project"])
    for(const associationOwner of [undefined,"project","1".repeat(32)]){
      const f=libraryAssociationFixture(ids=>({footprints:[{uuid:ids.footprint,libraryUuid:associationOwner}]}));
      if(requestedOwner===undefined)delete f.args.pairs[0].footprint_library_uuid;
      else f.args.pairs[0].footprint_library_uuid=requestedOwner;
      const result=await runAction("verify_component_library_bindings",f.api,f.args);
      const row=result.resolved_pairs[0];
      assert.equal(result.ok,true);
      assert.equal(row.device_found,true);
      assert.equal(row.footprint_found,true);
      assert.equal(row.requested_footprint_is_device_bound,true);
      assert.equal(row.requested_footprint_library_uuid,requestedOwner??null);
      assert.ok(row.footprint_lookup_attempts.every(item=>item.owner_matches_requested===null));
    }
});

test("component library audit rejects a wrong association UUID despite an exact Footprint owner",async()=>{
  for(const format of ["array","legacy"]){
    const f=libraryAssociationFixture(ids=>format==="array"?
      {footprints:[{uuid:"8".repeat(32),libraryUuid:ids.owner,isPrimary:true}]}:
      {footprint:{uuid:"8".repeat(32),libraryUuid:ids.owner}});
    const result=await runAction("verify_component_library_bindings",f.api,f.args);
    const row=result.resolved_pairs[0];
    assert.equal(result.ok,true);
    assert.equal(row.device_found,true,format);
    assert.equal(row.footprint_found,true,format);
    assert.equal(row.requested_footprint_is_device_bound,false,format);
  }
});

test("component library audit preserves exact project focus and unique Board gates",async()=>{
  for(const mismatch of ["project","focus","duplicate-board","post-lookup-focus"]){
    const f=libraryBindingFixture();
    if(mismatch==="project")f.state.project={uuid:"8".repeat(32)};
    if(mismatch==="focus")f.state.focus={...f.state.focus,uuid:"8".repeat(16)};
    if(mismatch==="duplicate-board")f.state.boards.push({...f.state.boards[0]});
    if(mismatch==="post-lookup-focus")f.handlers.footprint=async uuid=>{
      f.state.focus={...f.state.focus,uuid:"8".repeat(16)};return {uuid};
    };
    const result=await runAction("verify_component_library_bindings",f.api,f.args);
    assert.equal(result.status,"target_mismatch",mismatch);
    if(mismatch!=="post-lookup-focus")assert.deepEqual(f.requests.device,[]);
  }
});

test("Device library search returns compact exact-property lookup rows", async () => {
  const projectUuid="a".repeat(32),pcbUuid="b".repeat(16),libraryUuid="c".repeat(32);
  const deviceUuid="d".repeat(32),symbolUuid="e".repeat(32),footprintUuid="f".repeat(32);
  const properties=[];
  const api={
    dmt_Project:{getCurrentProjectInfo:async()=>({uuid:projectUuid})},
    dmt_SelectControl:{getCurrentDocumentInfo:async()=>({uuid:pcbUuid,parentProjectUuid:projectUuid,documentType:3})},
    dmt_Board:{getAllBoardsInfo:async()=>[{name:"Test Board",parentProjectUuid:projectUuid,pcb:{uuid:pcbUuid},schematic:{uuid:"1".repeat(16)}}]},
    lib_Device:{search:async()=>[],searchByProperties:async(query,library)=>{
      properties.push([query,library]);
      return [{uuid:deviceUuid,libraryUuid:library,name:"Exact device",supplierId:"C1523",
        symbol:{uuid:symbolUuid,libraryUuid:library},footprint:{uuid:footprintUuid,libraryUuid:library}}];
    }}
  };
  const result=await runAction("search_device_library_exact_names",api,{expected_project_uuid:projectUuid,
    expected_document_uuid:pcbUuid,pcb_uuid:pcbUuid,library_uuid:libraryUuid,queries:[{
      device_uuid:deviceUuid,device_name:"Exact device",symbol_uuid:symbolUuid,footprint_uuids:[footprintUuid],
      search_properties:[{key:"supplierId",value:"C1523"}]}]});
  assert.equal(result.ok,true,JSON.stringify(result));
  assert.deepEqual(properties,[[{supplierId:"C1523"},libraryUuid]]);
  assert.equal(result.results[0].property_search_results[0].results[0].uuid,deviceUuid);
  assert.equal(result.results[0].property_search_results[0].results[0].symbol_uuid,symbolUuid);
  assert.equal(result.results[0].exact_name_match_count,0);
});

test("Device library search accepts the project-library selector",async()=>{
  const projectUuid="a".repeat(32),pcbUuid="b".repeat(16),deviceUuid="d".repeat(32);
  const symbolUuid="e".repeat(32),footprintUuid="f".repeat(32),calls=[];
  const api={
    dmt_Project:{getCurrentProjectInfo:async()=>({uuid:projectUuid})},
    dmt_SelectControl:{getCurrentDocumentInfo:async()=>({uuid:pcbUuid,parentProjectUuid:projectUuid,documentType:3})},
    dmt_Board:{getAllBoardsInfo:async()=>[{name:"Layout",parentProjectUuid:projectUuid,pcb:{uuid:pcbUuid}}]},
    lib_Device:{search:async(name,library)=>{
      calls.push([name,library]);
      return [{uuid:deviceUuid,name,libraryUuid:library,symbol:{uuid:symbolUuid,libraryUuid:"library-uuid"},
        footprint:{uuid:footprintUuid,libraryUuid:"library-uuid"}}];
    }}
  };
  const result=await runAction("search_device_library_exact_names",api,{
    expected_project_uuid:projectUuid,expected_document_uuid:pcbUuid,pcb_uuid:pcbUuid,library_uuid:"project",
    queries:[{device_uuid:"c".repeat(16),device_name:"G1_SOURCE_U3_TEST",symbol_uuid:symbolUuid,
      footprint_uuids:[footprintUuid]}]
  });
  assert.equal(result.ok,true,JSON.stringify(result));
  assert.equal(result.results[0].exact_name_match_count,1);
  assert.equal(result.results[0].exact_name_matches[0].uuid,deviceUuid);
  assert.deepEqual(calls,[["G1_SOURCE_U3_TEST","project"]]);
});

test("project Device creation checks exact source associations and verifies its one returned identity",async()=>{
  const projectUuid="a".repeat(32),pcbUuid="b".repeat(16),sourceDeviceUuid="c".repeat(16);
  const symbolUuid="d".repeat(16),symbolLibraryUuid="e".repeat(32);
  const footprintUuid="f".repeat(16),footprintLibraryUuid="1".repeat(32);
  const secondFootprintUuid="4".repeat(16),secondFootprintLibraryUuid="5".repeat(32);
  const createdUuid="2".repeat(32),projectLibraryUuid="project";let createCalls=0;
  const expectedFootprints=[{uuid:footprintUuid,libraryUuid:footprintLibraryUuid,isPrimary:true},
    {uuid:secondFootprintUuid,libraryUuid:secondFootprintLibraryUuid,isPrimary:false}];
  const api={
    dmt_Project:{getCurrentProjectInfo:async()=>({uuid:projectUuid}),waitForReady:async()=>true},
    dmt_SelectControl:{getCurrentDocumentInfo:async()=>({uuid:pcbUuid,parentProjectUuid:projectUuid,documentType:3})},
    dmt_Board:{getAllBoardsInfo:async()=>[{name:"Layout",parentProjectUuid:projectUuid,pcb:{uuid:pcbUuid},schematic:{uuid:"3".repeat(16)}}]},
    lib_LibrariesList:{getProjectLibraryUuid:async()=>projectLibraryUuid},
    lib_Symbol:{get:async(uuid,libraryUuid)=>uuid===symbolUuid&&libraryUuid===symbolLibraryUuid?
      {uuid,libraryUuid,type:2}:undefined},
    lib_Footprint:{get:async(uuid,libraryUuid)=>
      (uuid===footprintUuid&&libraryUuid===footprintLibraryUuid)||
      (uuid===secondFootprintUuid&&libraryUuid===secondFootprintLibraryUuid)?{uuid,libraryUuid}:undefined},
    lib_Device:{search:async()=>[],create:async(libraryUuid,name,_classification,association)=>{
      createCalls++;
      assert.equal(libraryUuid,projectLibraryUuid);
      assert.deepEqual(association,{symbol:{uuid:symbolUuid,libraryUuid:symbolLibraryUuid},footprints:expectedFootprints});
      return createdUuid;
    },get:async(uuid,libraryUuid)=>uuid===createdUuid&&libraryUuid===projectLibraryUuid?
      {uuid,libraryUuid,name:"G1_SOURCE_U3_RP2040",association:{symbol:{type:2,uuid:symbolUuid,libraryUuid:symbolLibraryUuid},footprints:expectedFootprints}}:undefined}
  };
  const result=await runAction("create_exact_project_device",api,{expected_project_uuid:projectUuid,pcb_uuid:pcbUuid,
    source_device_uuid:sourceDeviceUuid,device_name:"G1_SOURCE_U3_RP2040",symbol_uuid:symbolUuid,
    symbol_library_uuid:symbolLibraryUuid,symbol_lookup_library_uuid:symbolLibraryUuid,symbol_type:2,
    footprints:[{uuid:footprintUuid,library_uuid:footprintLibraryUuid,lookup_library_uuid:footprintLibraryUuid,is_primary:true},
      {uuid:secondFootprintUuid,library_uuid:secondFootprintLibraryUuid,
        lookup_library_uuid:secondFootprintLibraryUuid,is_primary:false}]});
  assert.equal(result.ok,true,JSON.stringify(result));
  assert.equal(result.status,"created_and_verified");
  assert.equal(result.create_api_invoked,true);
  assert.equal(result.created_device_uuid,createdUuid);
  assert.equal(createCalls,1);
});

test("project Device preflight mismatch reports that the create API was not invoked",async()=>{
  const projectUuid="a".repeat(32),pcbUuid="b".repeat(16);
  const api={
    dmt_Project:{getCurrentProjectInfo:async()=>({uuid:projectUuid}),waitForReady:async()=>true},
    dmt_SelectControl:{getCurrentDocumentInfo:async()=>({uuid:pcbUuid,parentProjectUuid:projectUuid,documentType:3})},
    dmt_Board:{getAllBoardsInfo:async()=>[{name:"Layout",parentProjectUuid:projectUuid,pcb:{uuid:pcbUuid}}]},
    lib_LibrariesList:{getProjectLibraryUuid:async()=>"project"},
    lib_Device:{search:async()=>[],get:async()=>undefined,
      create:async()=>{throw new Error("Must not call create after failed identity resolution");}},
    lib_Symbol:{get:async()=>undefined},
    lib_Footprint:{get:async()=>undefined}
  };
  const result=await runAction("create_exact_project_device",api,{
    expected_project_uuid:projectUuid,pcb_uuid:pcbUuid,source_device_uuid:"c".repeat(16),
    device_name:"G1_SOURCE_U3_PREFLIGHT_TEST",symbol_uuid:"d".repeat(16),
    symbol_library_uuid:"e".repeat(32),symbol_lookup_library_uuid:"e".repeat(32),symbol_type:2,
    footprints:[{uuid:"f".repeat(16),library_uuid:"1".repeat(32),
      lookup_library_uuid:"1".repeat(32),is_primary:true}]
  });
  assert.equal(result.status,"target_mismatch");
  assert.equal(result.create_api_invoked,false);
});

test("project Device API failure retains bounded structured fields and redacts credentials",async()=>{
  const projectUuid="a".repeat(32),pcbUuid="b".repeat(16),symbolUuid="d".repeat(16);
  const symbolLibrary="e".repeat(32),footprintUuid="f".repeat(16),footprintLibrary="1".repeat(32);
  const api={
    dmt_Project:{getCurrentProjectInfo:async()=>({uuid:projectUuid}),waitForReady:async()=>true},
    dmt_SelectControl:{getCurrentDocumentInfo:async()=>({uuid:pcbUuid,parentProjectUuid:projectUuid,documentType:3})},
    dmt_Board:{getAllBoardsInfo:async()=>[{name:"Layout",parentProjectUuid:projectUuid,pcb:{uuid:pcbUuid}}]},
    lib_LibrariesList:{getProjectLibraryUuid:async()=>"project"},
    lib_Symbol:{get:async(uuid,libraryUuid)=>uuid===symbolUuid&&libraryUuid===symbolLibrary?
      {uuid,libraryUuid,type:2}:undefined},
    lib_Footprint:{get:async(uuid,libraryUuid)=>uuid===footprintUuid&&libraryUuid===footprintLibrary?
      {uuid,libraryUuid}:undefined},
    lib_Device:{search:async()=>[],create:async()=>{
      throw {code:"LIB_DEVICE_REJECTED",message:"api_key=secret-value C:\\private\\device.eli unsupported association",status:400};
    },get:async()=>undefined}
  };
  const result=await runAction("create_exact_project_device",api,{
    expected_project_uuid:projectUuid,pcb_uuid:pcbUuid,source_device_uuid:"c".repeat(16),
    device_name:"G1_SOURCE_U3_ERROR_TEST",symbol_uuid:symbolUuid,symbol_library_uuid:symbolLibrary,
    symbol_lookup_library_uuid:symbolLibrary,symbol_type:2,
    footprints:[{uuid:footprintUuid,library_uuid:footprintLibrary,lookup_library_uuid:footprintLibrary,is_primary:true}]
  });
  assert.equal(result.status,"create_failed");
  assert.equal(result.create_api_invoked,true);
  assert.equal(result.error_fields.code,"LIB_DEVICE_REJECTED");
  assert.equal(result.error_fields.status,400);
  assert.match(result.error_fields.message,/\[credential redacted\]/);
  assert.match(result.error_fields.message,/\[path redacted\]/);
  assert.ok(!JSON.stringify(result).includes("secret-value"));
});

test("import diagnostic capture searches only fixed terms and redacts sensitive fields", async () => {
  const calls=[];
  const api={
    sys_Log:{find:async term=>{
      calls.push(term);
      return term==="rp2040-minimal-power-symbol-v1"?[{
        timestamp:NOW,
        type:"error",
        message:"Import failed for rp2040-minimal-power-symbol-v1 at D:\\\\temp\\\\private.zip uuid 0123456789abcdef0123456789abcdef api_key=secret-value"
      }]:[];
    }}
  };

  const result=await runAction("inspect_import_diagnostics",api,{});

  assert.equal(result.status,"observed");
  assert.equal(result.read_only,true);
  assert.ok(result.search_terms.includes("rp2040-g1-public-v3-20261129"));
  assert.ok(result.search_terms.includes("3b14d09b65e3938d"));
  assert.ok(result.search_terms.includes("fc31f36a31460927"));
  assert.ok(result.search_terms.includes("importChanges"));
  assert.ok(result.search_terms.includes("lib_Device.create"));
  assert.ok(result.search_terms.includes("G1_SOURCE_U3"));
  assert.equal(result.matching_entry_count,1);
  assert.equal(result.entries.length,1);
  assert.match(result.entries[0].message,/\[path redacted\]/);
  assert.match(result.entries[0].message,/\[identifier redacted\]/);
  assert.match(result.entries[0].message,/\[credential redacted\]/);
  assert.deepEqual(calls,result.search_terms);
  assert.ok(!result.entries[0].message.includes("secret-value"));
});

test("Device package capture saves bytes from the exact native Device UUID", async()=>{
  const f=makeApi();
  const projectUuid="a".repeat(32),pcbUuid="b".repeat(32),schematicUuid="c".repeat(32);
  const deviceUuid="d".repeat(32),deviceLibraryUuid="e".repeat(32);
  f.state.project={uuid:projectUuid};
  f.state.focus={uuid:pcbUuid,parentProjectUuid:projectUuid,documentType:3};
  f.state.boards=[{name:"Test Board",parentProjectUuid:projectUuid,pcb:{uuid:pcbUuid},schematic:{uuid:schematicUuid}}];
  const raw=new TextEncoder().encode("native device package");
  const buffer=raw.buffer.slice(raw.byteOffset,raw.byteOffset+raw.byteLength);
  const libraryCalls=[];
  f.api.lib_Device={get:async(uuid,libraryUuid)=>{
    libraryCalls.push([uuid,libraryUuid??null]);
    return uuid===deviceUuid?{uuid,name:"Exact Device"}:null;
  }};
  f.api.lib_LibrariesList={getProjectLibraryUuid:async()=>"f".repeat(32),getSystemLibraryUuid:async()=>"1".repeat(32)};
  f.api.sys_FileManager.getDeviceFileByDeviceUuid=async(...args)=>{
    libraryCalls.push(args);
    return {size:raw.byteLength,arrayBuffer:async()=>buffer};
  };
  f.api.sys_FileSystem.saveFileToFileSystem=async(path,file)=>{
    f.calls.savedFiles[path]=new Uint8Array(await file.arrayBuffer());
    return true;
  };
  const artifactDirectory="D:/PCB/local/eda-snapshots/g0-device-libraries/test/batch-01";
  const result=await runAction("capture_device_library_sources",f.api,{expected_project_uuid:projectUuid,
    expected_document_uuid:pcbUuid,pcb_uuid:pcbUuid,artifact_directory:artifactDirectory,device_uuids:[deviceUuid]});
  assert.equal(result.ok,true,JSON.stringify(result));
  assert.equal(result.read_only_design,true);
  assert.deepEqual(libraryCalls,[[deviceUuid,null],[deviceUuid,undefined,"elibz2"]]);
  const path=`${artifactDirectory}/${deviceUuid}.elibz2`;
  assert.equal(Buffer.from(f.calls.savedFiles[path]).toString(),"native device package");
  assert.equal(result.artifacts[0].sha256,crypto.createHash("sha256").update(raw).digest("hex"));
  assert.equal(result.artifacts[0].device_library_uuid,null);
  assert.equal(Buffer.from(result.artifacts[0].bytes_base64,"base64").toString(),"native device package");
});

test("Device package capture fails closed without the native package getter",async()=>{
  const f=makeApi();
  const projectUuid="a".repeat(32),pcbUuid="b".repeat(32);
  f.state.project={uuid:projectUuid};
  f.state.focus={uuid:pcbUuid,parentProjectUuid:projectUuid,documentType:3};
  f.state.boards=[{name:"Test Board",parentProjectUuid:projectUuid,pcb:{uuid:pcbUuid},schematic:{uuid:"c".repeat(32)}}];
  f.api.lib_Device={get:async()=>({uuid:"d".repeat(32),libraryUuid:"e".repeat(32)})};
  f.api.lib_LibrariesList={getProjectLibraryUuid:async()=>"f".repeat(32),getSystemLibraryUuid:async()=>"1".repeat(32)};
  const result=await runAction("capture_device_library_sources",f.api,{expected_project_uuid:projectUuid,
    expected_document_uuid:pcbUuid,pcb_uuid:pcbUuid,artifact_directory:"D:/PCB/local/g0/device-library",
    device_uuids:["d".repeat(32)]});
  assert.equal(result.status,"unsupported");
  assert.deepEqual(f.calls.savedFiles,{});
});

test("Device package probe includes the observed project-library sentinel",async()=>{
  const f=makeApi();
  const projectUuid="a".repeat(32),pcbUuid="b".repeat(16),deviceUuid="c".repeat(16);
  const systemLibraryUuid="d".repeat(32);
  f.state.project={uuid:projectUuid};
  f.state.focus={uuid:pcbUuid,parentProjectUuid:projectUuid,documentType:3};
  f.state.boards=[{name:"Test Board",parentProjectUuid:projectUuid,pcb:{uuid:pcbUuid},
    schematic:{uuid:"e".repeat(16)}}];
  f.api.lib_LibrariesList={getProjectLibraryUuid:async()=>"project",
    getPersonalLibraryUuid:async()=>null,getSystemLibraryUuid:async()=>systemLibraryUuid};
  const raw=new TextEncoder().encode("project Device package");
  const buffer=raw.buffer.slice(raw.byteOffset,raw.byteOffset+raw.byteLength);
  const calls=[];
  f.api.sys_FileManager.getDeviceFileByDeviceUuid=async(...args)=>{
    calls.push(args);
    if(args[1]!=="project")return null;
    return {size:raw.byteLength,name:"device.elibz2",arrayBuffer:async()=>buffer};
  };

  const result=await runAction("probe_device_package_by_uuid",f.api,{expected_project_uuid:projectUuid,
    expected_document_uuid:pcbUuid,pcb_uuid:pcbUuid,device_uuid:deviceUuid});

  assert.equal(result.ok,true);
  assert.equal(result.status,"observed");
  assert.deepEqual(result.library_uuid_candidates,["project",systemLibraryUuid,null]);
  assert.deepEqual(calls,[[deviceUuid,"project","elibz2"]]);
  assert.equal(result.artifact.sha256,crypto.createHash("sha256").update(raw).digest("hex"));
  assert.equal(Buffer.from(result.artifact.bytes_base64,"base64").toString(),"project Device package");
});

test("project-only Device package probe uses one project selector and reports file fields separately",async()=>{
  const f=makeApi();
  const projectUuid="a".repeat(32),pcbUuid="b".repeat(16),deviceUuid="c".repeat(16);
  const projectLibraryUuid="project";
  f.state.project={uuid:projectUuid};
  f.state.focus={uuid:pcbUuid,parentProjectUuid:projectUuid,documentType:3};
  f.state.boards=[{name:"Test Board",parentProjectUuid:projectUuid,pcb:{uuid:pcbUuid},
    schematic:{uuid:"e".repeat(16)}}];
  const libraryCalls=[];
  f.api.lib_LibrariesList={getProjectLibraryUuid:async()=>{
    libraryCalls.push("project");return projectLibraryUuid;
  }};
  const raw=new TextEncoder().encode("project-only package bytes");
  const buffer=raw.buffer.slice(raw.byteOffset,raw.byteOffset+raw.byteLength);
  const packageCalls=[];
  f.api.sys_FileManager.getDeviceFileByDeviceUuid=async(...args)=>{
    packageCalls.push(args);
    return {uuid:deviceUuid,libraryUuid:projectLibraryUuid,name:"device.elibz2",
      size:raw.byteLength,arrayBuffer:async()=>buffer};
  };

  const result=await runAction("probe_device_package_by_uuid",f.api,{...TARGET,pcb_uuid:pcbUuid,
    expected_document_uuid:pcbUuid,expected_project_uuid:projectUuid,device_uuid:deviceUuid,scope:"project_only"});

  assert.equal(result.ok,true);
  assert.equal(result.scope,"project_only");
  assert.deepEqual(libraryCalls,["project"]);
  assert.deepEqual(result.library_uuid_candidates,[projectLibraryUuid]);
  assert.deepEqual(packageCalls,[[deviceUuid,projectLibraryUuid,"elibz2"]]);
  assert.equal(result.artifact.selector_library_uuid,projectLibraryUuid);
  assert.deepEqual(result.artifact.returned_file_identity,
    {uuid:deviceUuid,library_uuid:projectLibraryUuid,name:"device.elibz2"});
});

test("project-only Device package permission error never falls back or exposes error text",async()=>{
  const f=makeApi();
  const projectUuid="a".repeat(32),pcbUuid="b".repeat(16),deviceUuid="c".repeat(16);
  const projectLibraryUuid="d".repeat(32);
  f.state.project={uuid:projectUuid};
  f.state.focus={uuid:pcbUuid,parentProjectUuid:projectUuid,documentType:3};
  f.state.boards=[{name:"Test Board",parentProjectUuid:projectUuid,pcb:{uuid:pcbUuid},
    schematic:{uuid:"e".repeat(16)}}];
  f.api.lib_LibrariesList={getProjectLibraryUuid:async()=>projectLibraryUuid};
  const packageCalls=[];
  f.api.sys_FileManager.getDeviceFileByDeviceUuid=async(...args)=>{
    packageCalls.push(args);
    const error=new Error("access_token=secret D:\\private\\source.elibz2");
    error.code="TEAM_LIBRARY_DOWNLOAD_DENIED";
    throw error;
  };

  const result=await runAction("probe_device_package_by_uuid",f.api,{...TARGET,pcb_uuid:pcbUuid,
    expected_document_uuid:pcbUuid,expected_project_uuid:projectUuid,device_uuid:deviceUuid,scope:"project_only"});

  assert.equal(result.ok,true);
  assert.equal(result.status,"unavailable");
  assert.equal(result.lookups.length,1);
  assert.equal(result.lookups[0].error_code,"TEAM_LIBRARY_DOWNLOAD_DENIED");
  assert.equal("error_message" in result.lookups[0],false);
  assert.doesNotMatch(JSON.stringify(result),/secret|private|access_token/i);
  assert.deepEqual(packageCalls,[[deviceUuid,projectLibraryUuid,"elibz2"]]);
});

test("project-only Device package probe rejects unsupported scope before lookup",async()=>{
  const f=makeApi();
  const projectUuid="a".repeat(32),pcbUuid="b".repeat(16),deviceUuid="c".repeat(16);
  f.state.project={uuid:projectUuid};
  f.state.focus={uuid:pcbUuid,parentProjectUuid:projectUuid,documentType:3};
  f.state.boards=[{name:"Test Board",parentProjectUuid:projectUuid,pcb:{uuid:pcbUuid},
    schematic:{uuid:"e".repeat(16)}}];
  let packageCalls=0;
  f.api.sys_FileManager.getDeviceFileByDeviceUuid=async()=>{packageCalls+=1;return null;};

  const result=await runAction("probe_device_package_by_uuid",f.api,{...TARGET,pcb_uuid:pcbUuid,
    expected_document_uuid:pcbUuid,expected_project_uuid:projectUuid,device_uuid:deviceUuid,scope:"personal"});

  assert.equal(result.status,"rejected");
  assert.equal(packageCalls,0);
});

test("project-only Device package probe stops when its library UUID is unavailable",async()=>{
  const f=makeApi();
  const projectUuid="a".repeat(32),pcbUuid="b".repeat(16),deviceUuid="c".repeat(16);
  f.state.project={uuid:projectUuid};
  f.state.focus={uuid:pcbUuid,parentProjectUuid:projectUuid,documentType:3};
  f.state.boards=[{name:"Test Board",parentProjectUuid:projectUuid,pcb:{uuid:pcbUuid},
    schematic:{uuid:"e".repeat(16)}}];
  f.api.lib_LibrariesList={getProjectLibraryUuid:async()=>undefined};
  let packageCalls=0;
  f.api.sys_FileManager.getDeviceFileByDeviceUuid=async()=>{packageCalls+=1;return null;};

  const result=await runAction("probe_device_package_by_uuid",f.api,{...TARGET,pcb_uuid:pcbUuid,
    expected_document_uuid:pcbUuid,expected_project_uuid:projectUuid,device_uuid:deviceUuid,scope:"project_only"});

  assert.equal(result.status,"unavailable");
  assert.deepEqual(result.lookups,[]);
  assert.equal(packageCalls,0);
});

test("project-only Device package probe records selector getter errors without package lookup",async()=>{
  const f=makeApi();
  const projectUuid="a".repeat(32),pcbUuid="b".repeat(16),deviceUuid="c".repeat(16);
  f.state.project={uuid:projectUuid};
  f.state.focus={uuid:pcbUuid,parentProjectUuid:projectUuid,documentType:3};
  f.state.boards=[{name:"Test Board",parentProjectUuid:projectUuid,pcb:{uuid:pcbUuid},
    schematic:{uuid:"e".repeat(16)}}];
  f.api.lib_LibrariesList={getProjectLibraryUuid:async()=>{
    const error=new Error("authorization=secret D:\\private\\library");
    error.code="PROJECT_SELECTOR_UNAVAILABLE";
    throw error;
  }};
  let packageCalls=0;
  f.api.sys_FileManager.getDeviceFileByDeviceUuid=async()=>{packageCalls+=1;return null;};

  const result=await runAction("probe_device_package_by_uuid",f.api,{...TARGET,pcb_uuid:pcbUuid,
    expected_document_uuid:pcbUuid,expected_project_uuid:projectUuid,device_uuid:deviceUuid,scope:"project_only"});

  assert.equal(result.status,"unavailable");
  assert.equal(result.error_name,"Error");
  assert.equal(result.error_code,"PROJECT_SELECTOR_UNAVAILABLE");
  assert.doesNotMatch(JSON.stringify(result),/secret|private|authorization=/i);
  assert.equal(packageCalls,0);
});

test("mapping source capture uses exact library UUID fallbacks and preserves symbol pins and footprint pads",async()=>{
  const f=makeApi();
  const projectUuid="a".repeat(32),pcbUuid="b".repeat(32),schematicUuid="c".repeat(32);
  const deviceUuid="d".repeat(32),symbolUuid="e".repeat(32),footprintUuid="f".repeat(32);
  const projectLibraryUuid="1".repeat(32),systemLibraryUuid="2".repeat(32);
  f.state.project={uuid:projectUuid};f.state.focus={uuid:pcbUuid,parentProjectUuid:projectUuid,documentType:3};
  f.state.boards=[{name:"Test Board",parentProjectUuid:projectUuid,pcb:{uuid:pcbUuid},schematic:{uuid:schematicUuid}}];
  f.api.lib_LibrariesList={getProjectLibraryUuid:async()=>projectLibraryUuid,getSystemLibraryUuid:async()=>systemLibraryUuid};
  f.api.lib_Device={get:async uuid=>uuid===deviceUuid?{uuid,libraryUuid:projectLibraryUuid,association:{symbolUuid}}:undefined};
  f.api.lib_Symbol={getDocumentSource:async(uuid,library)=>library===systemLibraryUuid?JSON.stringify({primitive:[{primitiveId:"pin-1",pinNumber:"1",pinName:"GND"}]}):undefined};
  f.api.lib_Footprint={getDocumentSource:async(uuid,library)=>library===systemLibraryUuid?JSON.stringify({primitive:[{primitiveId:"pad-a",padNumber:"1"},{primitiveId:"pad-b",padNumber:"2"}]}):undefined};
  const result=await runAction("capture_library_mapping_sources",f.api,{expected_project_uuid:projectUuid,
    expected_document_uuid:pcbUuid,pcb_uuid:pcbUuid,pairs:[{device_uuid:deviceUuid,footprint_uuid:footprintUuid}]});
  assert.equal(result.ok,true,JSON.stringify(result));
  assert.equal(result.pairs[0].symbol.status,"observed");assert.equal(result.pairs[0].footprint.status,"observed");
  assert.equal(result.pairs[0].symbol.library_uuid,systemLibraryUuid);assert.equal(result.pairs[0].footprint.library_uuid,systemLibraryUuid);
  assert.deepEqual(result.pairs[0].symbol.records.map(row=>row.pin_number),["1"]);
  assert.deepEqual(result.pairs[0].footprint.records.map(row=>row.pad_number),["1","2"]);
});

test("mapping source capture reports exact Symbol and Footprint geometry without inferring a map",async()=>{
  const f=makeApi();
  const projectUuid="a".repeat(32),pcbUuid="b".repeat(32),schematicUuid="c".repeat(32);
  const deviceUuid="d".repeat(32),symbolUuid="e".repeat(32),footprintUuid="f".repeat(32);
  const libraryUuid="1".repeat(32);
  f.state.project={uuid:projectUuid};f.state.focus={uuid:pcbUuid,parentProjectUuid:projectUuid,documentType:3};
  f.state.boards=[{name:"Test Board",parentProjectUuid:projectUuid,pcb:{uuid:pcbUuid},schematic:{uuid:schematicUuid}}];
  f.api.lib_LibrariesList={getProjectLibraryUuid:async()=>undefined,getSystemLibraryUuid:async()=>libraryUuid};
  f.api.lib_Device={get:async uuid=>uuid===deviceUuid?{uuid,libraryUuid,association:{symbolUuid}}:undefined};
  f.api.lib_Symbol={getDocumentSource:async()=>"not-a-json-library-document",getGeometry:async(uuid,library)=>library===libraryUuid?
    {pins:[{pinId:"pin-1",pinNumber:"A1",pinName:"GND"}]}:undefined};
  f.api.lib_Footprint={getDocumentSource:async()=>"not-a-json-library-document",getGeometry:async(uuid,library)=>library===libraryUuid?
    {pads:[{padId:"pad-1",padNumber:"1",shape:"RECT",plated:false}]}:undefined};
  const result=await runAction("capture_library_mapping_sources",f.api,{expected_project_uuid:projectUuid,
    expected_document_uuid:pcbUuid,pcb_uuid:pcbUuid,pairs:[{device_uuid:deviceUuid,symbol_uuid:symbolUuid,
      footprint_uuid:footprintUuid,symbol_library_uuid:libraryUuid,footprint_library_uuid:libraryUuid}]});
  assert.equal(result.ok,true,JSON.stringify(result));
  assert.equal(result.pairs[0].symbol.status,"geometry_observed");
  assert.equal(result.pairs[0].footprint.status,"geometry_observed");
  assert.deepEqual(result.pairs[0].symbol.geometry_records.map(row=>row.pin_number),["A1"]);
  assert.deepEqual(result.pairs[0].footprint.geometry_records.map(row=>row.pad_number),["1"]);
  assert.ok(result.pairs[0].symbol.lookup_attempts.some(row=>row.status==="unsupported_malformed_source"));
  assert.equal(result.pin_to_pad_mapping_status,undefined);
});

function mappingSourceFixture(){
  const f=libraryBindingFixture();
  f.sourceCalls={symbol:[],footprint:[],geometry:[],file:[]};
  f.api.lib_LibrariesList.getProjectLibraryUuid=async()=>"project";
  f.handlers.device=async(uuid,library)=>library==="project"?{uuid,libraryUuid:"project",
    association:{symbolUuid:f.ids.symbol,symbol:{uuid:f.ids.symbol,libraryUuid:"project"},
      footprint:{uuid:f.ids.footprint,libraryUuid:"project"}}}:undefined;
  for(const [kind,group] of [["symbol","lib_Symbol"],["footprint","lib_Footprint"]])
    f.api[group].getDocumentSource=async(uuid,library)=>{
      f.sourceCalls[kind].push([uuid,library]);
      return library!=="project"?undefined:JSON.stringify({primitive:kind==="symbol"?
        [{primitiveId:"pin-1",pinNumber:"1",pinName:"GND"}]:[{primitiveId:"pad-1",padNumber:"1"}]});
    };
  return f;
}

test("mapping source capture retains the project selector for exact source records",async()=>{
  const f=mappingSourceFixture();
  const result=await runAction("capture_library_mapping_sources",f.api,f.args);
  assert.equal(result.ok,true);
  assert.equal(result.status,"observed");
  assert.equal(result.project_library_uuid,"project");
  assert.ok(f.requests.device.some(args=>args[0]===f.ids.device&&args[1]==="project"));
  assert.deepEqual(f.sourceCalls.symbol,[[f.ids.symbol,"project"]]);
  assert.deepEqual(f.sourceCalls.footprint,[[f.ids.footprint,"project"]]);
  assert.equal(result.pairs[0].symbol.status,"observed");
  assert.equal(result.pairs[0].footprint.status,"observed");
  assert.deepEqual(result.pairs[0].symbol.records.map(row=>row.pin_number),["1"]);
  assert.deepEqual(result.pairs[0].footprint.records.map(row=>row.pad_number),["1"]);
  assert.equal(result.pin_to_pad_mapping_status,undefined);
  assert.equal(result.pairs[0].pin_to_pad_mapping_status,undefined);
});

test("mapping source capture permits project geometry fallback without undefined geometry owner",async()=>{
  const f=mappingSourceFixture();
  for(const [kind,group] of [["symbol","lib_Symbol"],["footprint","lib_Footprint"]]){
    f.api[group].getDocumentSource=async(uuid,library)=>{f.sourceCalls[kind].push([uuid,library]);return undefined;};
    f.api[group].getGeometry=async(uuid,library)=>{
      f.sourceCalls.geometry.push([kind,uuid,library]);
      return library!=="project"?undefined:kind==="symbol"?
        {pins:[{pinId:"pin-1",pinNumber:"A1",pinName:"GND"}]}:{pads:[{padId:"pad-1",padNumber:"1"}]};
    };
  }
  const result=await runAction("capture_library_mapping_sources",f.api,f.args);
  assert.equal(result.ok,true);
  assert.equal(result.pairs[0].symbol.status,"geometry_observed");
  assert.equal(result.pairs[0].footprint.status,"geometry_observed");
  assert.deepEqual(f.sourceCalls.geometry,[["symbol",f.ids.symbol,"project"],["footprint",f.ids.footprint,"project"]]);
  assert.ok(f.sourceCalls.geometry.every(args=>args[2]!==undefined));
  assert.equal(result.pin_to_pad_mapping_status,undefined);
});

test("mapping source capture rejects arbitrary caller library selectors before reads",async()=>{
  for(const field of ["symbol_library_uuid","footprint_library_uuid"]){
    const f=mappingSourceFixture();f.args.pairs[0][field]="arbitrary-selector";
    const result=await runAction("capture_library_mapping_sources",f.api,f.args);
    assert.equal(result.status,"rejected",field);
    assert.deepEqual(f.requests.device,[]);
    assert.deepEqual(f.sourceCalls.symbol,[]);
    assert.deepEqual(f.sourceCalls.footprint,[]);
  }
});

test("mapping source capture filters arbitrary runtime and association selectors from every API",async()=>{
  const valid=value=>value===undefined||value==="project"||typeof value==="string"&&/^[0-9a-f]{8,64}$/i.test(value);
  for(const mode of ["runtime-invalid","association-invalid","all-invalid"]){
    const f=mappingSourceFixture();
    if(mode!=="association-invalid")f.api.lib_LibrariesList.getProjectLibraryUuid=async()=>"arbitrary-selector";
    if(mode==="all-invalid")f.api.lib_LibrariesList.getSystemLibraryUuid=async()=>"arbitrary-selector";
    f.handlers.device=async(uuid,library)=>{
      const selected=mode==="runtime-invalid"?f.ids.system:mode==="association-invalid"?"project":undefined;
      return library===selected?{uuid,libraryUuid:"arbitrary-selector",association:{symbolUuid:f.ids.symbol,
        symbol:{uuid:f.ids.symbol,libraryUuid:"arbitrary-selector"},
        footprint:{uuid:f.ids.footprint,libraryUuid:"arbitrary-selector"}}}:undefined;
    };
    f.api.sys_FileManager={};
    for(const [kind,group,fileMethod] of [["symbol","lib_Symbol","getSymbolFileBySymbolUuid"],
      ["footprint","lib_Footprint","getFootprintFileByFootprintUuid"]]){
      f.api[group].getDocumentSource=async(uuid,library)=>{f.sourceCalls[kind].push([uuid,library]);return undefined;};
      f.api[group].getGeometry=async(uuid,library)=>{f.sourceCalls.geometry.push([kind,uuid,library]);return undefined;};
      f.api.sys_FileManager[fileMethod]=async(uuid,library)=>{f.sourceCalls.file.push([kind,uuid,library]);return undefined;};
    }
    const result=await runAction("capture_library_mapping_sources",f.api,f.args);
    assert.equal(result.ok,true,mode);
    assert.ok(f.requests.device.every(args=>valid(args[1])),mode);
    for(const kind of ["symbol","footprint"])
      assert.ok(f.sourceCalls[kind].every(args=>valid(args[1])),`${mode}/${kind}`);
    assert.ok(f.sourceCalls.geometry.every(args=>args[2]!==undefined&&valid(args[2])),mode);
    assert.ok(f.sourceCalls.file.every(args=>valid(args[2])),mode);
    assert.ok(f.sourceCalls.file.length>0,mode);
    assert.equal(result.pin_to_pad_mapping_status,undefined);
  }
});

test("mapping source capture still rejects target drift after successful project source reads",async()=>{
  const f=mappingSourceFixture(),getSource=f.api.lib_Footprint.getDocumentSource;
  f.api.lib_Footprint.getDocumentSource=async(...args)=>{
    const source=await getSource(...args);
    f.state.focus={...f.state.focus,uuid:"8".repeat(16)};
    return source;
  };
  const result=await runAction("capture_library_mapping_sources",f.api,f.args);
  assert.equal(result.status,"target_mismatch");
  assert.deepEqual(f.sourceCalls.footprint,[[f.ids.footprint,"project"]]);
});

test("local EPRO2 import saves and opens one offline EPRJ3 project",async()=>{
  const f=makeApi(),sourcePath="D:/PCB/local/g0/source-project.epro2";
  const directory="D:/PCB/local/g0/native-project",projectUuid="a".repeat(64);
  const raw=new TextEncoder().encode("isolated epro2 archive"),buffer=raw.buffer.slice(raw.byteOffset,raw.byteOffset+raw.byteLength);
  const importedCalls=[];
  f.state.project=null;
  f.state.boards=[{name:"Core",parentProjectUuid:projectUuid,pcb:{uuid:"b".repeat(32)},
    schematic:{uuid:"c".repeat(32),page:[{uuid:"page-1"}]}}];
  f.api.sys_Environment.isOnlineMode=()=>false;
  f.api.sys_Environment.isHalfOfflineMode=()=>true;
  f.api.sys_Environment.isOfflineMode=()=>false;
  f.api.dmt_Project.openProject=async uuid=>{importedCalls.push(["openProject",uuid]);f.state.project={uuid};return true;};
  f.api.dmt_Project.waitForReady=async(uuid,timeout)=>{importedCalls.push(["waitForReady",uuid,timeout]);return uuid===projectUuid;};
  f.api.dmt_Board.getAllBoardsInfo=async()=>f.state.boards;
  f.api.sys_FileSystem.readFileFromFileSystem=async path=>{importedCalls.push(["read",path]);
    return {size:raw.byteLength,arrayBuffer:async()=>buffer};};
  f.api.sys_FileManager.importProjectByProjectFile=async(...args)=>{importedCalls.push(["import",...args.slice(1)]);
    return {uuid:projectUuid,name:"native-project",friendlyName:"G0 isolated"};};
  const result=await runAction("import_local_epro2",f.api,{source_path:sourcePath,
    project_directory:directory,expected_source_sha256:crypto.createHash("sha256").update(raw).digest("hex")});
  assert.equal(result.ok,true,JSON.stringify(result));
  assert.equal(result.status,"local_project_imported");
  assert.equal(result.local_only,true);assert.equal(result.cloud_upload,false);
  assert.equal(result.project_uuid,projectUuid);assert.equal(result.boards.length,1);
  assert.deepEqual(importedCalls[0],["read",sourcePath]);
  assert.deepEqual(importedCalls[1],["import","JLCEDA Pro",{associateFootprint:true,associate3DModel:false},
    {operation:"Offline Client Local Path",folderPath:directory,fileFormat:"eprj3"}]);
  assert.deepEqual(importedCalls.slice(2),[["openProject",projectUuid],["waitForReady",projectUuid,60000]]);
});

test("public EPRO2 local import accepts only its repository/commit path and hash-named destination",async()=>{
  const f=makeApi();f.state.project=null;
  f.api.sys_Environment.isOnlineMode=()=>false;
  f.api.sys_Environment.isHalfOfflineMode=()=>false;
  f.api.sys_Environment.isOfflineMode=()=>true;
  const commit="a".repeat(40),sourceHash="b".repeat(64);
  const sourcePath=`D:/PCB/local/board-challenges/sources/openemg/${commit}/OpenEMG.epro2`;
  const projectDirectory=`D:/PCB/local/drawing/public-projects/${sourceHash}`;
  let reads=0;
  f.api.sys_FileManager.importProjectByProjectFile=async()=>{throw new Error("archive bytes are intentionally unavailable in this path check");};
  f.api.sys_FileSystem.readFileFromFileSystem=async path=>{reads++;assert.equal(path,sourcePath);return null;};
  const result=await runAction("import_local_epro2",f.api,{
    source_path:sourcePath,project_directory:projectDirectory,expected_source_sha256:sourceHash
  });

  assert.equal(result.status,"unsupported");
  assert.equal(reads,1);
});

test("local EPRO2 import rejects online mode before reading or importing the archive",async()=>{
  const f=makeApi();f.state.project=null;
  f.api.sys_Environment.isOnlineMode=()=>true;
  f.api.sys_Environment.isHalfOfflineMode=()=>false;
  f.api.sys_Environment.isOfflineMode=()=>false;
  let reads=0,imports=0;
  f.api.sys_FileSystem.readFileFromFileSystem=async()=>{reads++;throw new Error("must not read online");};
  f.api.sys_FileManager.importProjectByProjectFile=async()=>{imports++;throw new Error("must not import online");};
  const result=await runAction("import_local_epro2",f.api,{source_path:"D:/PCB/local/g0/source-project.epro2",
    project_directory:"D:/PCB/local/g0/native-project",expected_source_sha256:"a".repeat(64)});
  assert.equal(result.status,"unsupported");
  assert.equal(reads,0);assert.equal(imports,0);
});

test("local EPRO2 import rejects an unrecognized archive path before reading it",async()=>{
  const f=makeApi();f.state.project=null;
  f.api.sys_Environment.isOnlineMode=()=>false;
  f.api.sys_Environment.isHalfOfflineMode=()=>false;
  f.api.sys_Environment.isOfflineMode=()=>true;
  let reads=0;
  f.api.sys_FileSystem.readFileFromFileSystem=async()=>{reads++;return null;};
  f.api.sys_FileManager={importProjectByProjectFile:async()=>{throw new Error("must not import an unrecognized path");}};
  const result=await runAction("import_local_epro2",f.api,{source_path:"D:/PCB/private.epro2",
    project_directory:"D:/PCB/local/g0/native-project",expected_source_sha256:"a".repeat(64)});
  assert.equal(result.status,"rejected");assert.equal(reads,0);
});

test("RP2040 local KiCad import rejects online mode before reading the archive",async()=>{
  const f=makeApi();f.state.project=null;
  f.api.sys_Environment.isOnlineMode=()=>true;
  f.api.sys_Environment.isHalfOfflineMode=()=>false;
  f.api.sys_Environment.isOfflineMode=()=>false;
  let reads=0,imports=0;
  f.api.sys_FileSystem.readFileFromFileSystem=async()=>{reads++;return null;};
  f.api.sys_FileManager={importProjectByProjectFile:async()=>{imports++;return undefined;}};
  const sourceHash="a49c3ab0da454da47ebed2c734300f9ea2842bc99baf99967485f60f3f8be83c";

  const result=await runAction("import_local_kicad_zip",f.api,{
    source_path:"D:/PCB/local/board-challenges/sources/rp2040-minimal-pro-global-label-compat-v3.zip",
    project_directory:`D:/PCB/local/board-challenges/native-projects/${sourceHash}`,
    expected_source_sha256:sourceHash});

  assert.equal(result.status,"precondition_failed_no_project_created");
  assert.equal(result.retry_allowed,true);assert.equal(result.archive_read,false);
  assert.equal(reads,0);assert.equal(imports,0);
});

test("RP2040 local KiCad import converts the exact source into offline EPRJ3 and verifies Boards",async()=>{
  const f=makeApi();f.state.project=null;
  const projectUuid="a".repeat(64),sourceHash="a49c3ab0da454da47ebed2c734300f9ea2842bc99baf99967485f60f3f8be83c";
  const sourcePath="D:/PCB/local/board-challenges/sources/rp2040-minimal-pro-global-label-compat-v3.zip";
  const projectDirectory=`D:/PCB/local/board-challenges/native-projects/${sourceHash}`;
  const bytes=new TextEncoder().encode("registered offline KiCad archive fixture");
  const buffer=bytes.buffer.slice(bytes.byteOffset,bytes.byteOffset+bytes.byteLength);
  const calls=[];
  f.state.boards=[{name:"RP2040",parentProjectUuid:projectUuid,
    pcb:{uuid:"b".repeat(32),name:"Board PCB"},
    schematic:{uuid:"c".repeat(32),name:"Board SCH",page:[{uuid:"page-1"}]}}];
  f.api.sys_Environment.isOnlineMode=()=>false;
  f.api.sys_Environment.isHalfOfflineMode=()=>true;
  f.api.sys_Environment.isOfflineMode=()=>false;
  f.api.sys_FileSystem.readFileFromFileSystem=async path=>{
    calls.push(["read",path]);
    return {name:"rp2040.zip",size:bytes.byteLength,arrayBuffer:async()=>buffer};
  };
  f.api.sys_FileManager={importProjectByProjectFile:async(...args)=>{
    calls.push(["import",...args.slice(1)]);
    return {uuid:projectUuid,name:"RP2040 EPRJ3",friendlyName:"RP2040 local"};
  }};
  f.api.dmt_Project.openProject=async uuid=>{
    calls.push(["open",uuid]);f.state.project={uuid};return true;
  };
  f.api.dmt_Project.waitForReady=async(uuid,timeout)=>{
    calls.push(["wait",uuid,timeout]);return uuid===projectUuid;
  };

  const originalCrypto=Object.getOwnPropertyDescriptor(globalThis,"crypto");
  Object.defineProperty(globalThis,"crypto",{configurable:true,value:{subtle:{digest:async()=>
    Uint8Array.from(sourceHash.match(/../g),byte=>parseInt(byte,16)).buffer}}});
  let result;
  try{
    result=await runAction("import_local_kicad_zip",f.api,{
      source_path:sourcePath,project_directory:projectDirectory,expected_source_sha256:sourceHash});
  }finally{
    if(originalCrypto)Object.defineProperty(globalThis,"crypto",originalCrypto);
    else delete globalThis.crypto;
  }

  assert.equal(result.ok,true,JSON.stringify(result));
  assert.equal(result.status,"local_kicad_project_imported");
  assert.equal(result.local_only,true);assert.equal(result.cloud_upload,false);
  assert.equal(result.file_format,"EPRJ3");assert.equal(result.project_uuid,projectUuid);
  assert.equal(result.boards.length,1);assert.equal(result.boards[0].pcb_uuid,"b".repeat(32));
  assert.deepEqual(calls[0],["read",sourcePath]);
  assert.deepEqual(calls[1],["import","KiCad",{associateFootprint:true,associate3DModel:false},
    {operation:"Offline Client Local Path",folderPath:projectDirectory,fileFormat:"EPRJ3"}]);
  assert.deepEqual(calls.slice(2),[["open",projectUuid],["wait",projectUuid,60000]]);
});

test("RP2040 local KiCad import makes a submitted import error non-retryable",async()=>{
  const f=makeApi();f.state.project=null;
  const sourceHash="a49c3ab0da454da47ebed2c734300f9ea2842bc99baf99967485f60f3f8be83c";
  const bytes=new TextEncoder().encode("archive");
  f.api.sys_Environment.isOnlineMode=()=>false;
  f.api.sys_Environment.isHalfOfflineMode=()=>false;
  f.api.sys_Environment.isOfflineMode=()=>true;
  f.api.sys_FileSystem.readFileFromFileSystem=async()=>({size:bytes.length,
    arrayBuffer:async()=>bytes.buffer.slice(bytes.byteOffset,bytes.byteOffset+bytes.byteLength)});
  f.api.sys_FileManager={importProjectByProjectFile:async()=>{throw new Error("import result not observable");}};

  const originalCrypto=Object.getOwnPropertyDescriptor(globalThis,"crypto");
  Object.defineProperty(globalThis,"crypto",{configurable:true,value:{subtle:{digest:async()=>
    Uint8Array.from(sourceHash.match(/../g),byte=>parseInt(byte,16)).buffer}}});
  let result;
  try{
    result=await runAction("import_local_kicad_zip",f.api,{
      source_path:"D:/PCB/local/board-challenges/sources/rp2040-minimal-pro-global-label-compat-v3.zip",
      project_directory:`D:/PCB/local/board-challenges/native-projects/${sourceHash}`,
      expected_source_sha256:sourceHash});
  }finally{
    if(originalCrypto)Object.defineProperty(globalThis,"crypto",originalCrypto);
    else delete globalThis.crypto;
  }
  assert.equal(result.status,"outcome_unknown");
  assert.equal(result.outcome_unknown,true);
  assert.equal(result.project_created,null);
  assert.equal(result.source_project_may_exist,true);
  assert.equal(result.retry_allowed,false);
});

test("RP2040 local KiCad import returning no UUID keeps project creation unknown",async()=>{
  const f=makeApi();f.state.project=null;
  const sourceHash="a49c3ab0da454da47ebed2c734300f9ea2842bc99baf99967485f60f3f8be83c";
  const bytes=new TextEncoder().encode("archive");
  f.api.sys_Environment.isOnlineMode=()=>false;
  f.api.sys_Environment.isHalfOfflineMode=()=>false;
  f.api.sys_Environment.isOfflineMode=()=>true;
  f.api.sys_FileSystem.readFileFromFileSystem=async()=>({size:bytes.length,
    arrayBuffer:async()=>bytes.buffer.slice(bytes.byteOffset,bytes.byteOffset+bytes.byteLength)});
  f.api.sys_FileManager={importProjectByProjectFile:async()=>undefined};

  const originalCrypto=Object.getOwnPropertyDescriptor(globalThis,"crypto");
  Object.defineProperty(globalThis,"crypto",{configurable:true,value:{subtle:{digest:async()=>
    Uint8Array.from(sourceHash.match(/../g),byte=>parseInt(byte,16)).buffer}}});
  let result;
  try{
    result=await runAction("import_local_kicad_zip",f.api,{
      source_path:"D:/PCB/local/board-challenges/sources/rp2040-minimal-pro-global-label-compat-v3.zip",
      project_directory:`D:/PCB/local/board-challenges/native-projects/${sourceHash}`,
      expected_source_sha256:sourceHash});
  }finally{
    if(originalCrypto)Object.defineProperty(globalThis,"crypto",originalCrypto);
    else delete globalThis.crypto;
  }
  assert.equal(result.status,"outcome_unknown");
  assert.equal(result.project_created,null);
  assert.equal(result.source_project_may_exist,true);
  assert.equal(result.retry_allowed,false);
});

test("authorized Pro EPRO2 cloud import targets one absent personal project and returns exact Boards",async()=>{
  const f=makeApi(),sourcePath="D:/PCB/local/g0/source-project.epro2";
  const projectSlug="pcb-g0-epro2-20261126",friendlyName="PCB G0 EPRO2 test 2026-11-26";
  const projectUuid="a".repeat(64),personalTeamUuid="b".repeat(32);
  const raw=new TextEncoder().encode("authorized isolated EPRO2"),buffer=raw.buffer.slice(raw.byteOffset,raw.byteOffset+raw.byteLength);
  const calls=[];
  f.state.project=null;
  f.api.sys_Environment.isOnlineMode=()=>true;
  f.api.sys_Environment.getUserInfo=()=>({uuid:"user-uuid"});
  f.api.dmt_Team={getAllTeamsInfo:async()=>[{name:"个人",uuid:personalTeamUuid}]};
  f.api.dmt_Project.getAllProjectsUuid=async uuid=>{calls.push(["list-projects",uuid]);return [];};
  f.api.dmt_Project.getProjectInfo=async uuid=>{calls.push(["project-info",uuid]);return null;};
  const boards=[
    {name:"Core",parentProjectUuid:projectUuid,pcb:{uuid:"c".repeat(32)},
      schematic:{uuid:"d".repeat(32),page:Array.from({length:9},(_,i)=>({uuid:`core-${i}`}))}},
    {name:"LCD",parentProjectUuid:projectUuid,pcb:{uuid:"e".repeat(32)},
      schematic:{uuid:"f".repeat(32),page:[{uuid:"lcd-page"}]}}
  ];
  f.api.sys_FileSystem.readFileFromFileSystem=async path=>{calls.push(["read",path]);
    return {size:raw.byteLength,arrayBuffer:async()=>buffer};};
  f.api.sys_FileManager={importProjectByProjectFile:async(...args)=>{
    calls.push(["import",...args.slice(1)]);return {uuid:projectUuid,name:projectSlug,friendlyName};
  }};
  f.api.dmt_Project.openProject=async uuid=>{f.state.project={uuid};return true;};
  f.api.dmt_Project.waitForReady=async uuid=>uuid===projectUuid;
  f.api.dmt_Project.getCurrentProjectInfo=async()=>f.state.project?{uuid:projectUuid}:undefined;
  f.api.dmt_Board.getAllBoardsInfo=async()=>boards;
  const result=await runAction("import_cloud_epro2",f.api,{source_path:sourcePath,
    expected_source_sha256:crypto.createHash("sha256").update(raw).digest("hex"),
    project_slug:projectSlug,project_friendly_name:friendlyName});
  assert.equal(result.ok,true,JSON.stringify(result));
  assert.equal(result.cloud_upload,true);assert.equal(result.project_uuid,projectUuid);
  assert.equal(result.boards.length,2);assert.equal(result.boards[1].schematic_page_count,1);
  assert.deepEqual(calls[0],["list-projects",personalTeamUuid]);
  assert.deepEqual(calls[1],["read",sourcePath]);
  assert.deepEqual(calls[2],["import","JLCEDA Pro",{importOption:"ImportDocument",associateFootprint:true,associate3DModel:false},
    {operation:"New Project",newProjectOwnerTeamUuid:personalTeamUuid,
      newProjectName:projectSlug,newProjectFriendlyName:friendlyName}]);
});

test("authorized Pro EPRO2 cloud import refuses an exact slug collision before reading",async()=>{
  const f=makeApi();f.state.project=null;
  f.api.sys_Environment.isOnlineMode=()=>true;
  f.api.sys_Environment.getUserInfo=()=>({uuid:"user-uuid"});
  f.api.dmt_Team={getAllTeamsInfo:async()=>[{name:"个人",uuid:"personal-team"}]};
  f.api.dmt_Project.getAllProjectsUuid=async()=>["existing-project"];
  f.api.dmt_Project.getProjectInfo=async()=>({uuid:"existing-project",name:"pcb-g0-epro2-20261126"});
  let reads=0,imports=0;
  f.api.sys_FileSystem.readFileFromFileSystem=async()=>{reads++;return null;};
  f.api.sys_FileManager={importProjectByProjectFile:async()=>{imports++;return null;}};
  const result=await runAction("import_cloud_epro2",f.api,{source_path:"D:/PCB/local/g0/source-project.epro2",
    expected_source_sha256:"a".repeat(64),project_slug:"pcb-g0-epro2-20261126",
    project_friendly_name:"PCB G0 EPRO2 test 2026-11-26"});
  assert.equal(result.status,"target_mismatch");
  assert.equal(reads,0);assert.equal(imports,0);
});

test("copper rebuild commits verified native fills without changing other source records", async () => {
  const f = makeApi();
  const pour = {
    getState_PrimitiveId: () => "pour-1",
    getState_Layer: () => 1,
    getState_Net: () => "GND"
  };
  const region = {
    getState_PrimitiveId: () => "poured-1",
    getState_PourPrimitiveId: () => "pour-1",
    getState_Layer: () => 1,
    getState_PourFills: () => [{id: "fill-1", fill: true}]
  };
  let pouredRows = [];
  let committed = false;
  let rolledBack = false;
  const originalSource = f.state.documentSource;
  const pourInstance = {
    ...pour,
    getCopperRegion: async () => pouredRows[0],
    rebuildCopperRegion: async () => {
      pouredRows = [region];
      f.state.documentSource += `\n${JSON.stringify({type: "POURED", ticket: 3, id: "poured-1"})}||${JSON.stringify({pourFill: []})}|`;
      return region;
    }
  };
  f.api.pcb_PrimitivePour.getAll=async()=>[pourInstance];
  f.api.pcb_PrimitivePoured = {getAll: async () => pouredRows};
  f.api.pcb_Document = {
    beginCommandGroup: async () => ({groupId: "group-1"}),
    commitCommandGroup: async () => { committed = true; return true; },
    rollbackCommandGroup: async () => { rolledBack = true; f.state.documentSource = originalSource; return true; }
  };
  const result = await runAction("rebuild_one_copper_pour", f.api, {
    pcb_uuid: TARGET.pcb_uuid,
    expected_project_uuid: TARGET.expected_project_uuid,
    pour_id:"pour-1",expected_layer:1,expected_net:"GND",
    expected_source_sha256:semanticSourceHash(originalSource),expected_non_pour_sha256:semanticSourceHash(originalSource),
    attempt_id: "a".repeat(32)
  });
  assert.equal(result.ok, true, JSON.stringify(result));
  assert.equal(result.copper_rebuilt, true);
  assert.equal(result.fill_after.fill_count, 1);
  assert.equal(result.source_identity_stable, true);
  assert.equal(committed, true);
  assert.equal(rolledBack, false);
});

test("copper rebuild rolls back when a pour fill is missing", async () => {
  const f = makeApi();
  const pour = {getState_PrimitiveId: () => "pour-1", getState_Layer: () => 1, getState_Net: () => "GND"};
  let rolledBack = false;
  const originalSource = f.state.documentSource;
  const pourInstance={...pour,getCopperRegion:async()=>undefined,
    rebuildCopperRegion:async()=>{f.state.documentSource+="\n{\"type\":\"POURED\"}||{}|";return undefined;}};
  f.api.pcb_PrimitivePour.getAll=async()=>[pourInstance];
  f.api.pcb_PrimitivePoured = {getAll: async () => []};
  f.api.pcb_Document = {
    beginCommandGroup: async () => ({groupId: "group-2"}),
    commitCommandGroup: async () => true,
    rollbackCommandGroup: async () => { rolledBack = true; f.state.documentSource = originalSource; return true; }
  };
  const result = await runAction("rebuild_one_copper_pour", f.api, {
    pcb_uuid: TARGET.pcb_uuid,
    expected_project_uuid: TARGET.expected_project_uuid,
    pour_id:"pour-1",expected_layer:1,expected_net:"GND",
    expected_source_sha256:semanticSourceHash(originalSource),expected_non_pour_sha256:semanticSourceHash(originalSource),
    attempt_id: "b".repeat(32)
  });
  assert.equal(result.ok, false);
  assert.equal(result.status, "rejected", JSON.stringify(result));
  assert.equal(result.rollback_verified, true);
  assert.equal(rolledBack, true);
  assert.equal(f.state.documentSource, originalSource);
});

test("one-pour rebuild verifies the exact outline and filled subregions", async () => {
  const f=makeApi();
  const original=f.state.documentSource;
  const region={getState_PourPrimitiveId:()=>"pour-1",getState_Layer:()=>1,
    getState_PourFills:()=>[{id:"fill-1",fill:true}]};
  let currentRegion;
  const pour={
    getState_PrimitiveId:()=>"pour-1",getState_Layer:()=>1,getState_Net:()=>"GND",
    getCopperRegion:async()=>currentRegion,
    rebuildCopperRegion:async()=>{
      currentRegion=region;
      f.state.documentSource+=`\n${JSON.stringify({type:"POURED",ticket:3,id:"poured-1"})}||${JSON.stringify({pourFill:[]})}|`;
      return region;
    }
  };
  f.api.pcb_PrimitivePour.getAll=async()=>[pour];
  f.api.pcb_Document.commitCommandGroup=async()=>true;
  const result=await runAction("rebuild_one_copper_pour",f.api,{
    pcb_uuid:TARGET.pcb_uuid,expected_project_uuid:TARGET.expected_project_uuid,
    pour_id:"pour-1",expected_layer:1,expected_net:"GND",attempt_id:"c".repeat(32),
    expected_source_sha256:semanticSourceHash(original),expected_non_pour_sha256:semanticSourceHash(original)
  });
  assert.equal(result.ok,true,JSON.stringify(result));
  assert.equal(result.pour_id,"pour-1");
  assert.equal(result.fill_before,null);
  assert.equal(result.fill_after.fill_count,1);
  assert.equal(result.fill_after.filled_count,1);
  assert.equal(result.source_identity_stable,true);
});

test("one-pour rebuild accepts the verified parent pour layer when Poured omits its layer getter",async()=>{
  const f=makeApi();const original=f.state.documentSource;
  const region={getState_PourPrimitiveId:()=>"pour-1",getState_PourFills:()=>[{id:"fill-1",fill:true}]};
  let currentRegion;
  const pour={getState_PrimitiveId:()=>"pour-1",getState_Layer:()=>1,getState_Net:()=>"GND",
    getCopperRegion:async()=>currentRegion,rebuildCopperRegion:async()=>{currentRegion=region;return region;}};
  f.api.pcb_PrimitivePour.getAll=async()=>[pour];
  f.api.pcb_Document.commitCommandGroup=async()=>true;
  const result=await runAction("rebuild_one_copper_pour",f.api,{
    pcb_uuid:TARGET.pcb_uuid,expected_project_uuid:TARGET.expected_project_uuid,
    pour_id:"pour-1",expected_layer:1,expected_net:"GND",attempt_id:"e".repeat(32),
    expected_source_sha256:semanticSourceHash(original),expected_non_pour_sha256:semanticSourceHash(original)
  });
  assert.equal(result.ok,true,JSON.stringify(result));
  assert.equal(result.fill_after.layer,1);
  assert.equal(result.fill_after.layer_source,"verified_parent_pour");
});

test("one-pour rebuild rolls back if the native fill readback is incomplete", async () => {
  const f=makeApi();
  const original=f.state.documentSource;
  let rolledBack=false;
  const pour={
    getState_PrimitiveId:()=>"pour-1",getState_Layer:()=>1,getState_Net:()=>"GND",
    getCopperRegion:async()=>undefined,
    rebuildCopperRegion:async()=>{f.state.documentSource+="\n{\"type\":\"POURED\"}||{}|";return undefined;}
  };
  f.api.pcb_PrimitivePour.getAll=async()=>[pour];
  f.api.pcb_Document.rollbackCommandGroup=async()=>{rolledBack=true;f.state.documentSource=original;return true;};
  const result=await runAction("rebuild_one_copper_pour",f.api,{
    pcb_uuid:TARGET.pcb_uuid,expected_project_uuid:TARGET.expected_project_uuid,
    pour_id:"pour-1",expected_layer:1,expected_net:"GND",attempt_id:"d".repeat(32),
    expected_source_sha256:semanticSourceHash(original),expected_non_pour_sha256:semanticSourceHash(original)
  });
  assert.equal(result.ok,false);
  assert.equal(result.status,"rejected",JSON.stringify(result));
  assert.equal(result.rollback_verified,true);
  assert.equal(rolledBack,true);
  assert.equal(f.state.documentSource,original);
});

function schematicOnlyProjectApi(options={}) {
  const projectUuid="a".repeat(64),schematicUuid="b".repeat(16),pageUuid="c".repeat(16);
  const pcbUuid="d".repeat(16),boardName="Board1";
  const calls={createPcb:0,save:0};
  const state={project:{uuid:projectUuid},boards:[{name:boardName,parentProjectUuid:projectUuid,
    pcb:options.existingPcb?{uuid:pcbUuid,name:"PCB1"}:null,
    schematic:{uuid:schematicUuid,name:"Schematic1",page:[{uuid:pageUuid,name:"Page1"}]}}],
    pcbs:options.existingPcb?[{uuid:pcbUuid,parentProjectUuid:projectUuid,parentBoardName:boardName}]:[],
    focus:null,components:[],nets:[],openedTabs:new Map()};
  const api={
    dmt_Project:{getCurrentProjectInfo:async()=>({...state.project}),waitForReady:async uuid=>uuid===projectUuid},
    dmt_Board:{getAllBoardsInfo:async()=>state.boards},
    dmt_Schematic:{getAllSchematicsInfo:async()=>[{uuid:schematicUuid,parentProjectUuid:projectUuid,
      name:"Schematic1",page:[{uuid:pageUuid,name:"Page1"}]}]},
    dmt_Pcb:{
      getAllPcbsInfo:async()=>state.pcbs,
      createPcb:async name=>{
        calls.createPcb++;
        if(options.createPcbError)throw new Error("fixture createPcb failure");
        if(name!==boardName)return undefined;
        state.boards[0].pcb={uuid:pcbUuid,name:"PCB1"};
        state.pcbs=[{uuid:pcbUuid,parentProjectUuid:projectUuid,parentBoardName:boardName}];
        return pcbUuid;
      }
    },
    dmt_EditorControl:{
      openDocument:async uuid=>{const tabId=`tab-${uuid}`;state.openedTabs.set(tabId,uuid);return tabId;},
      activateDocument:async tabId=>{
        const uuid=state.openedTabs.get(tabId);
        if(!uuid)return false;
        state.focus={uuid,parentProjectUuid:projectUuid,documentType:uuid===pageUuid?1:3};
        return true;
      },
      waitForDocumentReady:async tabId=>state.openedTabs.has(tabId)
    },
    dmt_SelectControl:{getCurrentDocumentInfo:async()=>state.focus?{...state.focus}:null},
    pcb_Document:{save:async()=>{calls.save++;return options.saveResult??true;}},
    pcb_PrimitiveComponent:{getAll:async()=>state.components},
    pcb_PrimitiveLine:{getAll:async()=>[]},
    pcb_PrimitiveVia:{getAll:async()=>[]},
    pcb_PrimitivePolyline:{getAll:async()=>[]},
    pcb_Net:{getAllNetsName:async()=>state.nets}
  };
  return {api,calls,state,projectUuid,schematicUuid,pageUuid,boardName,pcbUuid};
}

test("schematic-only project creates and saves one empty PCB on the exact Board/SCH",async()=>{
  const f=schematicOnlyProjectApi();
  const result=await runAction("create_empty_pcb_for_schematic_only_board",f.api,{
    expected_project_uuid:f.projectUuid,board_name:f.boardName,schematic_uuid:f.schematicUuid,
    page_uuid:f.pageUuid,attempt_id:"e".repeat(32)
  });

  assert.equal(result.ok,true,JSON.stringify(result));
  assert.equal(result.status,"empty_schematic_only_pcb_created");
  assert.equal(result.attempt_id,"e".repeat(32));
  assert.equal(result.pcb_uuid,f.pcbUuid);
  assert.deepEqual(result.inventory,{component_count:0,net_count:0,track_count:0,via_count:0,outline_count:0});
  assert.equal(result.native_save_returned_true,true);
  assert.deepEqual(f.calls,{createPcb:1,save:1});
  assert.doesNotMatch(JSON.stringify(result),/"(?:x|y|rotation)"\s*:/);
});

test("schematic-only PCB preconditions reject an existing PCB before writes",async()=>{
  const f=schematicOnlyProjectApi({existingPcb:true});
  const result=await runAction("create_empty_pcb_for_schematic_only_board",f.api,{
    expected_project_uuid:f.projectUuid,board_name:f.boardName,schematic_uuid:f.schematicUuid,
    page_uuid:f.pageUuid,attempt_id:"e".repeat(32)
  });

  assert.equal(result.status,"precondition_failed");
  assert.equal(result.write_started,false);
  assert.equal(result.retry_allowed,true);
  assert.equal(f.calls.createPcb,0);
});

test("schematic-only PCB creation failure is recorded as non-retryable unknown",async()=>{
  const f=schematicOnlyProjectApi({createPcbError:true});
  const result=await runAction("create_empty_pcb_for_schematic_only_board",f.api,{
    expected_project_uuid:f.projectUuid,board_name:f.boardName,schematic_uuid:f.schematicUuid,
    page_uuid:f.pageUuid,attempt_id:"e".repeat(32)
  });

  assert.equal(result.status,"outcome_unknown");
  assert.equal(result.write_started,true);
  assert.equal(result.pcb_created,null);
  assert.equal(result.retry_allowed,false);
  assert.equal(f.calls.createPcb,1);
});

test("schematic-only PCB save failure is partial and cannot be replayed",async()=>{
  const f=schematicOnlyProjectApi({saveResult:false});
  const result=await runAction("create_empty_pcb_for_schematic_only_board",f.api,{
    expected_project_uuid:f.projectUuid,board_name:f.boardName,schematic_uuid:f.schematicUuid,
    page_uuid:f.pageUuid,attempt_id:"e".repeat(32)
  });

  assert.equal(result.status,"save_unverified");
  assert.equal(result.pcb_created,true);
  assert.equal(result.retry_allowed,false);
  assert.equal(f.calls.createPcb,1);
  assert.equal(f.calls.save,1);
});

test("a mismatched focused target prevents canvas API reads", async () => {
  for (const action of ["inspect_project", "export_connectivity", "inspect_drc"]) {
    const {api, calls, state} = makeApi();
    state.drift();
    const result = await runAction(action, api, TARGET);
    assert.equal(result.ok, false, action);
    assert.equal(result.status, "target_mismatch", action);
    noCanvasReads(calls);
  }
});

test("a mismatched project prevents connectivity canvas reads", async () => {
  const {api, calls, state} = makeApi();
  state.focus.parentProjectUuid = "other-project";
  const result = await runAction("export_connectivity", api, TARGET);
  assert.equal(result.status, "target_mismatch");
  noCanvasReads(calls);
});

test("a nonmatching associated PCB is rejected before any canvas access", async () => {
  const {api, calls, state} = makeApi();
  state.boards[0].pcb.uuid = "other-pcb";
  const result = await runAction("export_connectivity", api, TARGET);
  assert.equal(result.status, "target_mismatch");
  noCanvasReads(calls);
});

test("project inspection discards data if focus changes after an asynchronous tree read", async () => {
  const {api, calls, state} = makeApi();
  api.dmt_Board.getAllBoardsInfo = async () => { calls.boards++; state.drift(); return state.boards; };
  const result = await runAction("inspect_project", api, TARGET);
  assert.equal(result.ok, false);
  assert.equal(result.status, "target_mismatch");
  noCanvasReads(calls);
});

test("project tree remains inspectable from project home with no focused canvas", async () => {
  const {api,state}=makeApi();state.focus=undefined;
  const result=await runAction("inspect_project",api,{});
  assert.equal(result.ok,true);
  assert.equal(result.current_document,null);
  assert.equal(result.project.uuid,TARGET.expected_project_uuid);
  assert.equal(result.boards[0].pcb.uuid,TARGET.pcb_uuid);
  assert.equal(result.pcbs[0].uuid,TARGET.pcb_uuid);
});

test("orphan Board recovery stops after explicit schematic import returns false", async () => {
  const calls = {imports: [], components: 0, lines: 0, nets: 0, boardCreations: 0};
  const projectUuid = "project-target";
  const sourcePcbUuid = "source-pcb";
  const sourceSchematicUuid = "source-sch";
  const layoutPcbUuid = "layout-pcb";
  const layoutSchematicUuid = "layout-sch";
  const boards = [
    {name: "Source", parentProjectUuid: projectUuid,
      pcb: {uuid: sourcePcbUuid}, schematic: {uuid: sourceSchematicUuid}},
    {name: "Layout", parentProjectUuid: projectUuid,
      pcb: {uuid: layoutPcbUuid}, schematic: {uuid: layoutSchematicUuid}}
  ];
  const api = {
    dmt_Project: {
      getCurrentProjectInfo: async () => ({uuid: projectUuid}),
      waitForReady: async () => true
    },
    dmt_Board: {
      getAllBoardsInfo: async () => boards,
      createBoard: async () => { calls.boardCreations++; return "unexpected"; }
    },
    dmt_Pcb: {getAllPcbsInfo: async () => [
      {uuid: sourcePcbUuid, parentProjectUuid: projectUuid},
      {uuid: layoutPcbUuid, parentProjectUuid: projectUuid}
    ]},
    dmt_Schematic: {getAllSchematicsInfo: async () => [
      {uuid: layoutSchematicUuid, parentProjectUuid: projectUuid}
    ]},
    dmt_EditorControl: {
      openDocument: async () => "layout-tab",
      activateDocument: async () => true,
      waitForDocumentReady: async () => true
    },
    dmt_SelectControl: {getCurrentDocumentInfo: async () => ({
      uuid: layoutPcbUuid, parentProjectUuid: projectUuid, documentType: 3
    })},
    pcb_Document: {importChanges: async (...args) => { calls.imports.push(args); return false; }},
    pcb_PrimitiveComponent: {getAll: async () => { calls.components++; return []; }},
    pcb_PrimitiveLine: {getAll: async () => { calls.lines++; return []; }},
    pcb_PrimitiveVia: {getAll: async () => []},
    pcb_PrimitivePolyline: {getAll: async () => []},
    pcb_Net: {getAllNetsName: async () => { calls.nets++; return []; }}
  };
  const result = await runAction("associate_reference_layout_board", api, {
    expected_project_uuid: projectUuid,
    source_board_name: "Source",
    source_pcb_uuid: sourcePcbUuid,
    source_schematic_uuid: sourceSchematicUuid,
    layout_pcb_uuid: layoutPcbUuid,
    layout_schematic_uuid: layoutSchematicUuid
  });

  assert.equal(result.ok, false);
  assert.equal(result.status, "partial");
  assert.equal(result.import_returned, false);
  assert.deepEqual(result.import_results, [{explicit_schematic_uuid: true, force: true, result: false}]);
  assert.deepEqual(calls.imports, [[layoutSchematicUuid, true]]);
  assert.equal(calls.components, 2);
  assert.equal(calls.boardCreations, 0);
  assert.equal(calls.lines, 0);
  assert.equal(calls.nets, 0);
});

test("project open targets only an empty session and verifies the selected UUID", async () => {
  const {api, calls, state} = makeApi();
  state.project = undefined;
  const result = await runAction("open_project_by_uuid", api, {expected_project_uuid: "project-target"});
  assert.equal(result.ok, true);
  assert.equal(result.already_open, false);
  assert.equal(result.project_uuid, "project-target");
  assert.equal(calls.openProject, 1);

  const {api:occupied, calls:occupiedCalls, state:occupiedState} = makeApi();
  occupiedState.project = {uuid: "other-project"};
  const denied = await runAction("open_project_by_uuid", occupied, {expected_project_uuid: "project-target"});
  assert.equal(denied.status, "target_mismatch");
  assert.equal(occupiedCalls.openProject, undefined);
});

test("opening a project PCB checks project association before changing focus",async()=>{
  const {api,calls}=makeApi();
  const result=await runAction("open_project_pcb",api,{pcb_uuid:TARGET.pcb_uuid,expected_project_uuid:TARGET.expected_project_uuid});
  assert.equal(result.ok,true);assert.equal(result.read_only,true);assert.equal(calls.opened,TARGET.pcb_uuid);
  const {api:wrong,calls:wrongCalls,state}=makeApi();state.boards[0].pcb.uuid="other-pcb";
  const denied=await runAction("open_project_pcb",wrong,{pcb_uuid:TARGET.pcb_uuid,expected_project_uuid:TARGET.expected_project_uuid});
  assert.equal(denied.status,"target_mismatch");assert.equal(wrongCalls.opened,undefined);
});

test("ratline inspection pages the whole focused PCB and groups nets",async()=>{
  const {api,calls,state}=makeApi();state.ratlines=Array.from({length:205},(_,i)=>({primitiveId:"r"+i,net:i%2?"GND":"VCC",startId:"a",endId:"b",length:10}));
  const result=await runAction("inspect_ratlines",api,TARGET);
  assert.equal(result.ok,true);assert.equal(result.unrouted_total,205);assert.equal(result.page_count,2);assert.equal(calls.ratlines,2);
  assert.deepEqual(result.nets.map(n=>n.count),[102,103]);assert.equal(result.nets.every(n=>n.samples.length===3),true);
});

test("ratline inspection stops on focus drift between pages",async()=>{
  const {api,calls,state}=makeApi();state.ratlines=Array.from({length:205},(_,i)=>({primitiveId:"r"+i,net:"GND",startId:"a",endId:"b",length:10}));
  api.pcb_Document.getRatlines=async({cursor,limit})=>{calls.ratlines++;const start=cursor?Number(cursor):0;const items=state.ratlines.slice(start,start+limit);state.drift();return {items,hasMore:start+items.length<state.ratlines.length,nextCursor:String(start+items.length)};};
  const result=await runAction("inspect_ratlines",api,TARGET);
  assert.equal(result.status,"target_mismatch");assert.equal(calls.ratlines,1);
});

test("connectivity export rejects focus drift while waiting for Board identity", async () => {
  const {api, calls, state} = makeApi();
  api.dmt_Board.getAllBoardsInfo = async () => { calls.boards++; state.drift(); return state.boards; };
  const result = await runAction("export_connectivity", api, TARGET);
  assert.equal(result.status, "target_mismatch");
  noCanvasReads(calls);
});

test("connectivity export discards netlist if focus changes during asynchronous file buffer read", async () => {
  const {api, calls, state} = makeApi();
  api.pcb_ManufactureData.getNetlistFile = async () => {
    calls.netlist++;
    return {size: 2, arrayBuffer: async () => { state.drift(); return new TextEncoder().encode("{}").buffer; }};
  };
  const result = await runAction("export_connectivity", api, TARGET);
  assert.equal(result.ok, false);
  assert.equal(result.status, "target_mismatch");
  assert.equal(calls.components, 0);
  assert.equal(calls.layers, 0);
});

test("native netlist bytes are saved locally and only digest metadata is returned",async()=>{
  const {api,calls}=makeApi();
  const result=await runAction("export_connectivity",api,TARGET);
  assert.equal(result.ok,true);assert.equal(calls.netlistSave,1);
  assert.equal(result.native_netlist.bytes,2);assert.match(result.native_netlist.sha256,/^[0-9a-f]{64}$/);
  assert.deepEqual(Array.from(calls.savedFiles[result.native_netlist.artifact_path]),[123,125]);
  assert.equal(Object.hasOwn(result.native_netlist,"text"),false);
});

test("bounded native netlist capture returns hash-checked bytes without EDA filesystem writes",async()=>{
  const {api,calls,state}=makeApi();
  const projectUuid="a".repeat(32),pcbUuid="b".repeat(32),schematicUuid="c".repeat(32);
  state.project={uuid:projectUuid};state.focus={uuid:pcbUuid,parentProjectUuid:projectUuid,documentType:3};
  state.boards=[{name:"Test Board",parentProjectUuid:projectUuid,pcb:{uuid:pcbUuid},
    schematic:{uuid:schematicUuid,page:[{uuid:"d".repeat(32),name:"P1"}]}}];
  state.documentSource=JSON.stringify({type:"DOCHEAD",ticket:1,id:"0123456789abcdef"})+"||"+
    JSON.stringify({uuid:pcbUuid,docType:"PCB",updateTime:1,client:"test",version:"test"})+"|\n";
  api.sys_FileSystem.saveFileToFileSystem=async()=>{calls.netlistSave++;return false;};
  const result=await runAction("capture_native_netlist",api,{expected_project_uuid:projectUuid,
    expected_document_uuid:pcbUuid,pcb_uuid:pcbUuid});
  assert.equal(result.ok,true,JSON.stringify(result));assert.equal(result.kind,"pcb");
  assert.equal(result.native_netlist.bytes,2);assert.equal(result.native_netlist.sha256,crypto.createHash("sha256").update("{}").digest("hex"));
  assert.equal(Buffer.from(result.native_netlist.bytes_base64,"base64").toString(),"{}");
  assert.equal(calls.netlistSave,0);
});

test("native schematic netlist capture requires a page linked to the exact Board",async()=>{
  const {api,state}=makeApi();
  const projectUuid="a".repeat(32),pcbUuid="b".repeat(32),pageUuid="d".repeat(32);
  state.project={uuid:projectUuid};state.focus={uuid:pageUuid,parentProjectUuid:projectUuid,documentType:1};
  state.boards=[{name:"Test Board",parentProjectUuid:projectUuid,pcb:{uuid:pcbUuid},
    schematic:{uuid:"c".repeat(32),page:[{uuid:pageUuid,name:"P1"}]}}];
  state.documentSource=JSON.stringify({type:"DOCHEAD",ticket:1,id:"0123456789abcdef"})+"||"+
    JSON.stringify({uuid:pageUuid,docType:"SCH_PAGE",updateTime:1,client:"test",version:"test"})+"|\n";
  const result=await runAction("capture_native_netlist",api,{expected_project_uuid:projectUuid,
    expected_document_uuid:pageUuid,pcb_uuid:pcbUuid});
  assert.equal(result.ok,true,JSON.stringify(result));assert.equal(result.kind,"schematic");
  assert.equal(result.document_uuid,pageUuid);assert.equal(result.pcb_uuid,pcbUuid);
});

test("live schematic pin capture reads explicit No-Connect semantics from one exact page",async()=>{
  const {api,state}=makeApi();
  const projectUuid="a".repeat(32),pcbUuid="b".repeat(32),schematicUuid="c".repeat(32),pageUuid="d".repeat(32);
  state.project={uuid:projectUuid};state.focus={uuid:pageUuid,parentProjectUuid:projectUuid,documentType:1};
  state.boards=[{name:"Test Board",parentProjectUuid:projectUuid,pcb:{uuid:pcbUuid},
    schematic:{uuid:schematicUuid,page:[{uuid:pageUuid,name:"P1"}]}}];
  state.documentSource=JSON.stringify({type:"DOCHEAD",ticket:1,id:"0123456789abcdef"})+"||"+
    JSON.stringify({uuid:pageUuid,docType:"SCH_PAGE",updateTime:1,client:"test",version:"test"})+"|\n";
  const pin={getState_PrimitiveId:()=>"pin-1",getState_PinNumber:()=>"1",getState_PinName:()=>"NC",
    getState_NoConnected:()=>true};
  const schematicComponent={getState_PrimitiveId:()=>"sch-component-1",getState_Designator:()=>"U1",
    getState_UniqueId:()=>"uid-1",getState_Component:()=>({uuid:"device-1",libraryUuid:"device-lib"}),
    getState_Symbol:()=>({uuid:"symbol-1",libraryUuid:"symbol-lib"}),
    getState_Footprint:()=>({uuid:"footprint-1",libraryUuid:"footprint-lib"}),
    getState_OtherProperty:()=>({Device:"device-1",Symbol:"symbol-1",Footprint:"footprint-1"}),
    getAllPins:async()=>[pin]};
  api.sch_PrimitiveComponent.getAll=async()=>[schematicComponent];
  const result=await runAction("capture_schematic_live_pins",api,{expected_project_uuid:projectUuid,
    expected_document_uuid:pageUuid,pcb_uuid:pcbUuid,board_name:"Test Board",schematic_uuid:schematicUuid,page_uuid:pageUuid});
  assert.equal(result.ok,true,JSON.stringify(result));assert.equal(result.pin_count,1);
  assert.equal(result.explicit_no_connect_count,1);assert.equal(result.pins[0].no_connected,true);
  assert.deepEqual(result.component_bindings[0],{
    component_id:"sch-component-1",designator:"U1",unique_id:"uid-1",
    device_uuid:"device-1",device_library_uuid:"device-lib",
    symbol_uuid:"symbol-1",symbol_library_uuid:"symbol-lib",
    footprint_uuid:"footprint-1",footprint_library_uuid:"footprint-lib",
    property_library_ids:{Device:"device-1",Symbol:"symbol-1",Footprint:"footprint-1"}
  });
});

test("RP2040 No-Connect transfer marks only source-verified J1 pin 4 and preserves the native connection signature",async()=>{
  const projectUuid="a".repeat(64),pcbUuid="b".repeat(16),schematicUuid="c".repeat(16),pageUuid="d".repeat(16);
  const sourceSha="b72204fe19d41573968c9c9178403c5ad20262923d339846dd24dffdd6306c25";
  let noConnected=false,saves=0,focused=pageUuid;
  const components={};
  const addComponent=(reference,count)=>{
    const pinInfoMap={};
    for(let index=1;index<=count;index++){
      const number=String(index);
      pinInfoMap[number]={number,name:number==="4"&&reference==="J1"?"ID":`P${number}`,
        net:reference==="J1"&&number==="4"?"":"GND",pinClass:"",pinDifferentialPairClass:""};
    }
    components[reference]={props:{Designator:reference,"Unique ID":reference,Device:`device-${reference}`,
      Footprint:`footprint-${reference}`,"Convert to PCB":"yes"},pinInfoMap};
  };
  addComponent("J1",11);addComponent("U3",16);
  for(let index=1;index<=35;index++)addComponent(`C${index}`,5);
  const netlist=()=>({projectId:projectUuid,components});
  const pin={getState_PrimitiveId:()=>"pin-j1-4",getState_PinNumber:()=>"4",
    getState_NoConnected:()=>noConnected,toAsync:()=>({
      setState_NoConnected:value=>{noConnected=value;},done:async()=>pin
    })};
  const schematicComponent={getState_Designator:()=>"J1",getState_UniqueId:()=>"J1",
    getAllPins:async()=>[pin]};
  const nativeBytes=()=>new TextEncoder().encode(JSON.stringify(netlist())).buffer;
  const api={
    dmt_Project:{getCurrentProjectInfo:async()=>({uuid:projectUuid})},
    dmt_Board:{getAllBoardsInfo:async()=>[{name:"Board1",parentProjectUuid:projectUuid,
      pcb:{uuid:pcbUuid},schematic:{uuid:schematicUuid,page:[{uuid:pageUuid,name:"P1"}]}}]},
    dmt_SelectControl:{getCurrentDocumentInfo:async()=>({uuid:focused,parentProjectUuid:projectUuid,documentType:1})},
    dmt_EditorControl:{openDocument:async uuid=>`tab-${uuid}`,activateDocument:async()=>true,
      waitForDocumentReady:async()=>true},
    sch_PrimitiveComponent:{getAll:async()=>[schematicComponent]},
    sch_ManufactureData:{getNetlistFile:async()=>{const bytes=nativeBytes();return {size:bytes.byteLength,arrayBuffer:async()=>bytes};}},
    sch_Document:{save:async()=>{saves++;return true;}},
    sys_FileManager:{getDocumentSource:async()=>JSON.stringify({type:"DOCHEAD",ticket:1,id:"0123456789abcdef"})+
      "||"+JSON.stringify({uuid:pageUuid,docType:"SCH_PAGE",nc:noConnected})+"|\n"}
  };
  const args={expected_project_uuid:projectUuid,board_name:"Board1",pcb_uuid:pcbUuid,
    schematic_uuid:schematicUuid,page_uuid:pageUuid,source_sha256:sourceSha,attempt_id:"e".repeat(32)};
  const result=await runAction("mark_rp2040_source_no_connect",api,args);
  assert.equal(result.ok,true,JSON.stringify(result));
  assert.equal(result.status,"source_verified_no_connect_marked");
  assert.equal(result.designator,"J1");assert.equal(result.pin_number,"4");
  assert.equal(result.before_no_connected,false);assert.equal(result.after_no_connected,true);
  assert.equal(result.save_returned_true,true);assert.equal(saves,1);
  assert.equal(result.connectivity_signature_sha256_before,result.connectivity_signature_sha256_after);
  assert.equal(result.schematic_component_count,37);assert.equal(result.schematic_pin_count,202);
  assert.equal(noConnected,true);
});

test("RP2040 No-Connect transfer rejects source drift before writes",async()=>{
  let writes=0;
  const result=await runAction("mark_rp2040_source_no_connect",{},{});
  assert.equal(result.ok,false);
  assert.equal(result.write_started,false);
  assert.equal(result.retry_allowed,true);
  const {api}=makeApi();
  api.sch_Document={save:async()=>{writes++;return true;}};
  const invalid=await runAction("mark_rp2040_source_no_connect",api,{
    expected_project_uuid:"a".repeat(64),board_name:"Board1",pcb_uuid:"b".repeat(16),
    schematic_uuid:"c".repeat(16),page_uuid:"d".repeat(16),source_sha256:"0".repeat(64),attempt_id:"e".repeat(32)});
  assert.equal(invalid.ok,false);assert.equal(invalid.write_started,false);assert.equal(writes,0);
});

test("schematic connectivity export reads only the exact Board-linked page", async () => {
  const {api, calls, state} = makeApi();
  state.focus = {uuid: "sch-page-1", parentProjectUuid: TARGET.expected_project_uuid, documentType: 1};
  state.documentSource = JSON.stringify({type: "DOCHEAD", ticket: 1, id: "0123456789abcdef"}) +
    "||" + JSON.stringify({uuid: "sch-page-1", docType: "SCH_PAGE", updateTime: 1, client: "test", version: "test"}) + "|\n";

  const result = await runAction("export_connectivity", api, {...TARGET, expected_document_uuid: "sch-page-1"});

  assert.equal(result.ok, true);
  assert.equal(result.kind, "schematic");
  assert.equal(result.document_uuid, "sch-page-1");
  assert.equal(result.schematic_uuid, "sch-target");
  assert.equal(result.units, "10mil");
  assert.equal(result.editor_version, "4.1.100");
  assert.match(result.source_document_sha256, /^[0-9a-f]{64}$/);
  assert.match(result.captured_at_utc, /^\d{4}-\d\d-\d\dT.*Z$/);
  assert.equal(calls.netlist, 1);
  assert.equal(calls.netlistSave, 1);
  assert.equal(calls.components, 0);
  assert.equal(calls.layers, 0);
  assert.equal(calls.freshDrc, 0);
  assert.equal(calls.cachedDrc, 0);
  assert.equal(Object.hasOwn(result.native_netlist, "text"), false);
});

test("large native netlist is streamed as a local File without returning its text",async()=>{
  const {api,calls}=makeApi();const bytes=new Uint8Array(400*1024);bytes.fill(65);
  api.pcb_ManufactureData.getNetlistFile=async()=>({name:"large.net",size:bytes.length,arrayBuffer:async()=>bytes.buffer});
  const result=await runAction("export_connectivity",api,TARGET);
  assert.equal(result.ok,true);assert.equal(result.native_netlist.bytes,bytes.length);
  assert.equal(calls.netlistSave,1);assert.equal(Object.hasOwn(result.native_netlist,"text"),false);
  assert.equal(calls.savedFiles[result.native_netlist.artifact_path].length,bytes.length);
});

test("connectivity export discards the result when asynchronous physical-pad reads change focus", async () => {
  const {api, calls, state} = makeApi();
  state.components[0].getAllPins = async () => { state.drift(); return [pad("a", "1")]; };
  const result = await runAction("export_connectivity", api, TARGET);
  assert.equal(result.ok, false);
  assert.equal(result.status, "target_mismatch");
  assert.equal(calls.layers, 0, "Do not query a different canvas after the pad read changed focus.");
});

test("an empty component read that changes focus must not fall through to another canvas's layer API", async () => {
  const {api, calls, state} = makeApi();
  api.pcb_PrimitiveComponent.getAll = async () => { calls.components++; state.drift(); return []; };
  const result = await runAction("export_connectivity", api, TARGET);
  assert.equal(result.status, "target_mismatch");
  assert.equal(calls.layers, 0);
});

test("explicit zero pagination limit is rejected rather than converted into a default", async () => {
  const {api} = makeApi();
  const result = await runAction("export_connectivity", api, {...TARGET, limit: 0});
  assert.equal(result.ok, false);
  assert.equal(result.status, "rejected");
});

test("physical pad identities remain distinct when logical pad numbers repeat", async () => {
  const {api} = makeApi();
  const result = await runAction("export_connectivity", api, TARGET);
  assert.equal(result.ok, true);
  assert.equal(result.pads.length, 3);
  assert.deepEqual(result.pads.map(p => p.pad_number), ["1", "1", "2"]);
  assert.equal(new Set(result.pads.map(p => p.primitive_id)).size, 3);
  assert.equal(result.components[0].physical_pad_count, 3);
  assert.equal(result.pagination.selected_physical_pads, 3);
  assert.equal(result.layer_count_total,1);
  assert.deepEqual(result.layers,[{id:1,name:undefined,type:"TOP",layer_status:undefined,locked:undefined}]);
});

test("physical-pad pagination preserves every repeated-number physical object", async () => {
  const {api, state} = makeApi();
  const pads = Array.from({length: 105}, (_, i) => pad(`physical-${String(i).padStart(3, "0")}`, "57"));
  state.components = [component("component-1", pads)];
  const first = await runAction("export_connectivity", api, {...TARGET, pad_offset: 0});
  const last = await runAction("export_connectivity", api, {...TARGET, pad_offset: first.pagination.next_pad_offset});
  assert.equal(first.pads.length, 100);
  assert.equal(first.pagination.selected_physical_pads, 105);
  assert.equal(first.pagination.next_pad_offset, 100);
  assert.equal(last.pads.length, 5);
  assert.equal(last.pagination.next_pad_offset, null);
  const joined = [...first.pads, ...last.pads];
  assert.equal(new Set(joined.map(p => p.primitive_id)).size, 105);
  assert.equal(joined.every(p => p.pad_number === "57"), true);
});

test("native PCB component-pad snapshot also retains standalone mechanical holes",async()=>{
  const {api,calls,state}=makeApi();
  const hole=pad("board-hole-1","MH1",null);
  delete hole.getState_ParentComponentPrimitiveId;
  hole.getState_Hole=()=>["ROUND",32];
  hole.getState_Metallization=()=>false;
  state.standalonePads=[hole];
  const artifact="D:/PCB/local/eda-snapshots/g0-snapshot.json";
  const result=await runAction("capture_pcb_component_snapshot",api,{...TARGET,artifact_path:artifact});
  assert.equal(result.ok,true,JSON.stringify(result));
  assert.equal(result.component_count,1);
  assert.equal(result.physical_pad_count,4);
  assert.equal(calls.savedFiles[artifact] instanceof Uint8Array,true);
  const snapshot=JSON.parse(new TextDecoder().decode(calls.savedFiles[artifact]));
  assert.equal(snapshot.pads.filter(item=>item.primitive_id==="board-hole-1").length,1);
  assert.equal(snapshot.pads.find(item=>item.primitive_id==="board-hole-1").component_id,null);
});

test("live PCB model retains repeated physical pads and standalone mechanical pads",async()=>{
  const {api,state}=makeApi();
  const projectUuid="a".repeat(32),pcbUuid="b".repeat(32),schematicUuid="c".repeat(32);
  state.project={uuid:projectUuid};state.focus={uuid:pcbUuid,parentProjectUuid:projectUuid,documentType:3};
  state.boards=[{name:"Test Board",parentProjectUuid:projectUuid,pcb:{uuid:pcbUuid},schematic:{uuid:schematicUuid}}];
  state.documentSource=JSON.stringify({type:"DOCHEAD",ticket:1,id:"0123456789abcdef"})+"||"+
    JSON.stringify({uuid:pcbUuid,docType:"PCB",updateTime:1,client:"test",version:"test"})+"|\n";
  const hole=pad("board-hole-1","1",null);delete hole.getState_ParentComponentPrimitiveId;
  hole.getState_Hole=()=>["ROUND",32];hole.getState_Metallization=()=>false;state.standalonePads=[hole];
  const result=await runAction("capture_pcb_live_model",api,{expected_project_uuid:projectUuid,
    expected_document_uuid:pcbUuid,pcb_uuid:pcbUuid});
  assert.equal(result.ok,true,JSON.stringify(result));assert.equal(result.component_count,1);
  assert.equal(result.physical_pad_count,4);assert.equal(result.standalone_pad_count,1);
  const pads=result.snapshot.pads;
  assert.deepEqual(pads.filter(row=>row.pad_number==="1"&&row.component_id!==null).map(row=>row.primitive_id),
    ["physical-a","physical-b"]);
  const mechanical=pads.find(row=>row.primitive_id==="board-hole-1");
  assert.equal(mechanical.component_id,null);assert.deepEqual(mechanical.hole,["ROUND",32]);
  assert.equal(mechanical.metallization,false);
  assert.equal(result.snapshot_sha256,crypto.createHash("sha256").update(JSON.stringify(result.snapshot)).digest("hex"));
});

test("targeted physical-pad semantic read preserves repeated pad IDs and mechanical hole attributes",async()=>{
  const f=makeApi();
  const projectUuid="a".repeat(32),pcbUuid="b".repeat(32);
  f.state.project={uuid:projectUuid};f.state.focus={uuid:pcbUuid,parentProjectUuid:projectUuid,documentType:3};
  f.state.boards=[{name:"Test Board",parentProjectUuid:projectUuid,pcb:{uuid:pcbUuid},
    schematic:{uuid:"c".repeat(32),page:[{uuid:"sch-page-1",name:"P1"}]}}];
  f.state.documentSource=JSON.stringify({type:"DOCHEAD",ticket:1,id:"0123456789abcdef"})+"||"+
    JSON.stringify({uuid:pcbUuid,docType:"PCB",updateTime:1,client:"test",version:"test"})+"|\n"+
    JSON.stringify({type:"NET",ticket:2,id:"fedcba9876543210"})+"||{}|";
  const hole=pad("mount-hole-1","1","GND");hole.getState_Hole=()=>["ROUND",32];hole.getState_Metallization=()=>false;
  const copperA=pad("mount-copper-a","1","GND");copperA.getState_Metallization=()=>true;
  const copperB=pad("mount-copper-b","1","GND");copperB.getState_Metallization=()=>true;
  f.state.components=[component("component-m1",[hole,copperA,copperB])];
  const result=await runAction("inspect_component_physical_pads",f.api,{expected_project_uuid:projectUuid,
    expected_document_uuid:pcbUuid,pcb_uuid:pcbUuid,designators:["U1"]});
  assert.equal(result.ok,true,JSON.stringify(result));
  assert.equal(result.component_count,1);assert.equal(result.physical_pad_count,3);
  assert.deepEqual(result.duplicate_pad_numbers,[{designator:"U1",pad_number:"1",physical_count:3,
    primitive_ids:["mount-hole-1","mount-copper-a","mount-copper-b"]}]);
  const rows=result.components[0].pads;
  assert.deepEqual(rows.map(row=>[row.hole,row.metallization]),[[["ROUND",32],false],[null,true],[null,true]]);
  assert.equal(result.read_only,true);
});

test("targeted physical-pad semantic read rejects source changes during capture",async()=>{
  const f=makeApi(),source=f.state.documentSource;let reads=0;
  const projectUuid="a".repeat(32),pcbUuid="b".repeat(32);
  f.state.project={uuid:projectUuid};f.state.focus={uuid:pcbUuid,parentProjectUuid:projectUuid,documentType:3};
  f.api.sys_FileManager.getDocumentSource=async()=>++reads===1?source:source+"changed";
  const result=await runAction("inspect_component_physical_pads",f.api,{expected_project_uuid:projectUuid,
    expected_document_uuid:pcbUuid,pcb_uuid:pcbUuid,designators:["U1"]});
  assert.equal(result.ok,false);assert.equal(result.status,"target_mismatch");
});

test("native logical netlist collapse preserves and explains duplicate physical pad instances",async()=>{
  const helper=fs.readFileSync(path.join(ACTION_DIR,"schematic_import_validation.js"),"utf8");
  const compare=new AsyncFunction("sourceExpected","pcbNetlist","actual",helper+
    "; return __SCHEMATIC_IMPORT_VALIDATION__.compareNativePcbNetlist(sourceExpected,pcbNetlist,actual);");
  const sourceExpected={components:[{unique_id:"UID1",designator:"M1",device_uuid:"device",footprint_uuid:"footprint"}],
    expected_physical_pad_net_map:new Map()};
  const pcbNetlist={components:{UID1:{props:{"Unique ID":"UID1",Designator:"M1",Device:"device",Footprint:"footprint"},
    pinInfoMap:{"1":{number:"1",net:"GND"}}}}};
  const actual={components:[{primitive_id:"component-1",unique_id:"UID1",designator:"M1"}],pads:[
    {component_id:"component-1",pad_number:"1",net:"GND",primitive_id:"pad-a"},
    {component_id:"component-1",pad_number:"1",net:"GND",primitive_id:"pad-b"},
    {component_id:"component-1",pad_number:"1",net:"GND",primitive_id:"pad-c"},
    {component_id:"component-1",pad_number:"1",net:"GND",primitive_id:"pad-d"}]};
  const result=await compare(sourceExpected,pcbNetlist,actual);
  assert.deepEqual(result.pad_net_mismatches,[]);
  assert.deepEqual(result.collapsed_duplicate_pad_instances,[{key:'["UID1","M1","1"]',logical_net_count:1,
    distinct_logical_nets:["GND"],physical_pad_count:4,physical_pad_ids:["pad-a","pad-b","pad-c","pad-d"],
    explanation:"PCB-native netlist declares connectivity by component and pad number; separate physical pad primitives with that same number are retained and compared individually to the schematic net."}]);
  actual.pads[3].net="VCC";
  const wrongNet=await compare(sourceExpected,pcbNetlist,actual);
  assert.equal(wrongNet.pad_net_mismatches.length,1);
  assert.deepEqual(wrongNet.pad_net_mismatches[0].physical_pad_ids,["pad-a","pad-b","pad-c","pad-d"]);
});

test("native unnumbered NPTH records require one exact live mechanical Pad and no source pin",async()=>{
  const helper=fs.readFileSync(path.join(ACTION_DIR,"schematic_import_validation.js"),"utf8");
  const compare=new AsyncFunction("sourceExpected","pcbNetlist","actual",helper+
    "; return __SCHEMATIC_IMPORT_VALIDATION__.compareNativePcbNetlist(sourceExpected,pcbNetlist,actual);");
  const expectedKey='["MH1","MH1",""]';
  const sourceExpected={components:[{unique_id:"MH1",designator:"MH1",device_uuid:"device",footprint_uuid:"footprint"}],
    expected_physical_pad_net_map:new Map()};
  const makePcbNetlist=(net=null)=>({components:{MH1:{props:{"Unique ID":"MH1",Designator:"MH1",Device:"device",Footprint:"footprint"},
    pinInfoMap:{"":{number:"",net}}}}});
  const makeActual=(pads=[{primitive_id:"hole-1",component_id:"component-mh1",pad_number:"",net:null,
    hole:["ROUND",10.8,10.8],metallization:false,special_pad:null}])=>({
      components:[{primitive_id:"component-mh1",unique_id:"MH1",designator:"MH1"}],
      pads:pads.map(pad=>({...pad,component_id:"component-mh1"})),
    });

  const accepted=await compare(sourceExpected,makePcbNetlist(),makeActual());
  assert.deepEqual(accepted.pad_net_mismatches,[]);
  assert.deepEqual(accepted.diagnostics,[]);

  const netted=await compare(sourceExpected,makePcbNetlist(),makeActual([{primitive_id:"hole-net",
    pad_number:"",net:"GND",hole:["ROUND",10.8,10.8],metallization:false,special_pad:null}]));
  assert.equal(netted.pad_net_mismatches.length,1);

  const plated=await compare(sourceExpected,makePcbNetlist(),makeActual([{primitive_id:"plated-hole",
    pad_number:"",net:null,hole:["ROUND",10.8,10.8],metallization:true,special_pad:null}]));
  assert.equal(plated.pad_net_mismatches.length,1);

  const logicalPinSource={...sourceExpected,expected_physical_pad_net_map:new Map([[expectedKey,{
    unique_id:"MH1",designator:"MH1",pin_number:"",nets:new Set([null]),
  }]])};
  const logicalPin=await compare(logicalPinSource,makePcbNetlist(),makeActual());
  assert.equal(logicalPin.diagnostics.length,1);
  assert.match(logicalPin.diagnostics[0],/conflicts with a source logical pin/);

  const duplicated=await compare(sourceExpected,makePcbNetlist(),makeActual([
    {primitive_id:"hole-a",pad_number:"",net:null,hole:["ROUND",10.8,10.8],metallization:false,special_pad:null},
    {primitive_id:"hole-b",pad_number:"",net:null,hole:["ROUND",10.8,10.8],metallization:false,special_pad:null},
  ]));
  assert.equal(duplicated.pad_net_mismatches.length,1);
  assert.match(duplicated.pad_net_mismatches[0].reason,/Multiple live NPTH Pads/);
});

test("cached DRC cannot pass even if its timestamp and state appear successful", async () => {
  const {api, calls} = makeApi();
  const result = await runAction("inspect_drc", api, {...TARGET, run: false});
  assert.equal(result.ok, true);
  assert.equal(result.run_requested, false);
  assert.equal(result.fresh_result, false);
  assert.equal(result.native_check_passed, false);
  assert.equal(calls.freshDrc, 0);
  assert.equal(calls.cachedDrc, 1);
});

test("a fresh complete native passed DRC can pass only its narrow native gate", async () => {
  const {api, calls} = makeApi();
  class AdvancingDate extends Date {
    static reads = 0;
    static now() { return NOW + Math.min(this.reads++, 1); }
  }
  const result = await runAction("inspect_drc", api, {...TARGET, run: true}, AdvancingDate);
  assert.equal(result.ok, true);
  assert.equal(result.fresh_result, true);
  assert.equal(result.native_check_passed, true);
  assert.equal(calls.freshDrc, 1);
  assert.equal(calls.cachedDrc, 0);
  assert.match(result.limitation, /not a schematic equivalence/);
});

for (const [label, override] of [
  ["failed items", {failedItems: 1}],
  ["incomplete state", {state: "incomplete"}],
  ["checking state", {state: "checking"}],
  ["not checked state", {state: "notChecked"}],
  ["failed state", {state: "failed"}],
  ["reported violations", {totalCount: 1, violations: [{rule: "clearance"}]}],
  ["same-millisecond equality", {checkedAt: NOW}],
  ["stale timestamp", {checkedAt: NOW - 1}],
  ["seconds timestamp", {checkedAt: Math.floor(NOW / 1000)}],
  ["far future timestamp", {checkedAt: NOW + 1001}],
  ["absent timestamp", {checkedAt: undefined}],
  ["unknown result schema", {totalCount: -1}]
]) {
  test(`DRC never passes ${label}`, async () => {
    const {api, state} = makeApi();
    Object.assign(state.drc, override);
    const result = await runAction("inspect_drc", api, {...TARGET, run: true});
    assert.equal(result.native_check_passed, false);
  });
}

test("a thrown native DRC is incomplete and cannot pass", async () => {
  const {api} = makeApi();
  api.pcb_Drc.checkDetailed = async () => { throw new Error("INCOMPLETE_RESULT"); };
  const result = await runAction("inspect_drc", api, {...TARGET, run: true});
  assert.equal(result.ok, false);
  assert.equal(result.status, "incomplete");
  assert.equal(result.native_check_passed, false);
});

test("focus drift after asynchronous DRC discards an otherwise passing result", async () => {
  const {api, state} = makeApi();
  api.pcb_Drc.checkDetailed = async () => { state.drift(); return state.drc; };
  const result = await runAction("inspect_drc", api, {...TARGET, run: true});
  assert.equal(result.ok, false);
  assert.equal(result.status, "target_mismatch");
  assert.equal(result.native_check_passed, false);
});

test("DRC cannot substitute cached results for an unavailable native detailed check", async () => {
  const {api, calls} = makeApi();
  delete api.pcb_Drc.checkDetailed;
  const result = await runAction("inspect_drc", api, {...TARGET, run: true});
  assert.equal(result.status, "unsupported");
  assert.equal(result.native_check_passed, false);
  assert.equal(calls.cachedDrc, 0);
});

test("Board cleanup removes only registered primary and derived test documents", async () => {
  const args={expected_project_uuid:"project",source_pcb_uuid:"source-pcb",source_schematic_uuid:"source-sch",
    copy_board_name:"test copy",copy_pcb_uuid:"copy-pcb",copy_schematic_uuid:"copy-sch",
    additional_test_documents:[{board_name:"derived test Board",pcb_uuid:"derived-pcb",schematic_uuid:"derived-sch"}]};
  const project={uuid:"project"};
  const state={boards:[
    {name:"source",parentProjectUuid:"project",pcb:{uuid:"source-pcb"},schematic:{uuid:"source-sch"}},
    {name:"test copy",parentProjectUuid:"project",pcb:{uuid:"copy-pcb"},schematic:{uuid:"copy-sch"}},
    {name:"derived test Board",parentProjectUuid:"project",pcb:{uuid:"derived-pcb"},schematic:{uuid:"derived-sch"}}
  ],pcbs:[{uuid:"source-pcb",parentProjectUuid:"project"},{uuid:"copy-pcb",parentProjectUuid:"project"},
    {uuid:"derived-pcb",parentProjectUuid:"project"}],
  schematics:[{uuid:"source-sch",parentProjectUuid:"project"},{uuid:"copy-sch",parentProjectUuid:"project"},
    {uuid:"derived-sch",parentProjectUuid:"project"}],deleteCalls:0,deletedPcbs:[],deletedSchematics:[]};
  const api={
    dmt_Project:{getCurrentProjectInfo:async()=>project,waitForReady:async()=>true},
    dmt_Board:{getAllBoardsInfo:async()=>state.boards,deleteBoard:async name=>{
      state.deleteCalls++;
      state.boards=state.boards.filter(board=>board.name!==name);
      return true;
    }},
    dmt_Pcb:{getAllPcbsInfo:async()=>state.pcbs,deletePcb:async id=>{
      state.deletedPcbs.push(id);state.pcbs=state.pcbs.filter(pcb=>pcb.uuid!==id);return true;
    }},
    dmt_Schematic:{getAllSchematicsInfo:async()=>state.schematics,deleteSchematic:async id=>{
      state.deletedSchematics.push(id);state.schematics=state.schematics.filter(schematic=>schematic.uuid!==id);return true;
    }}
  };

  const incomplete=await runAction("delete_gui_pcb_copy",api,args);
  assert.equal(incomplete.cleanup_verified,true,JSON.stringify(incomplete));
  assert.equal(incomplete.copy_pcb_document_present,false);
  assert.equal(incomplete.copy_schematic_document_present,false);
  assert.equal(state.deleteCalls,2);
  assert.deepEqual(state.deletedPcbs,["copy-pcb","derived-pcb"]);
  assert.deepEqual(state.deletedSchematics,["copy-sch","derived-sch"]);
  assert.deepEqual(state.boards.map(board=>board.name),["source"]);
  assert.deepEqual(state.pcbs.map(pcb=>pcb.uuid),["source-pcb"]);
  assert.deepEqual(state.schematics.map(schematic=>schematic.uuid),["source-sch"]);
});
