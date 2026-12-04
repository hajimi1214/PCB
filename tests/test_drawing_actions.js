const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {createHash} = require('node:crypto');
const AsyncFunction = Object.getPrototypeOf(async function(){}).constructor;
const DIR = path.resolve(__dirname,'../tools/eda_actions');
const target = {pcb_uuid:'pcb',expected_project_uuid:'project'};
const sha = s => createHash('sha256').update(s).digest('hex');

async function run(name,api,args={}) {
  return new AsyncFunction('eda','__CLI__',fs.readFileSync(path.join(DIR,'drawing_common.js'),'utf8')+'\n'+
    fs.readFileSync(path.join(DIR,name+'.js'),'utf8'))(api,{args:{...target,...args}});
}
async function runStandalone(name,api,args={}) {
  const helper=name==='create_board_from_schematic'||name==='verify_imported_board'?
    fs.readFileSync(path.join(DIR,'schematic_import_validation.js'),'utf8')+'\n':'';
  return new AsyncFunction('eda','__CLI__',helper+fs.readFileSync(path.join(DIR,name+'.js'),'utf8'))(api,{args});
}
function fixture() {
  const f = {calls:[],footprintLookups:[],focus:{uuid:'pcb',documentType:3,parentProjectUuid:'project'}};
  f.jobStatus={jobId:'job-1',state:'running',progress:40,partial:false};f.ratlines=[];
  f.board={nets:['GND','VCC'],layers:[{id:1,type:'SIGNAL',layerStatus:1,locked:false},{id:15,type:'SIGNAL',layerStatus:1,locked:false},{id:11,type:'OTHER',layerStatus:1,locked:false}],
      components:[{id:'c1',designator:'U1',x:100,y:100,rotation:90,layer:1,locked:false,device:{libraryUuid:'device-library',uuid:'device'},footprint:{libraryUuid:'footprint-library',uuid:'existing-footprint'},
      device:{libraryUuid:'fixture-device-library',uuid:'fixture-device',name:'Fixture Device'},
      footprint:{libraryUuid:'fixture-footprint-library',uuid:'fixture-footprint',name:'Fixture Footprint'},
      pads:[{id:'p1',number:'1',net:'GND',x:95,y:100,layer:1,pad_shape:['RECT',10,10],hole:null,metallization:true},
        {id:'p2',number:'1',net:'GND',x:105,y:100,layer:1,pad_shape:['RECT',10,10],hole:null,metallization:true}]}],lines:[],vias:[],outlines:[]};
  const primitive=o=>{
    if (!o) return undefined;
    const map={PrimitiveId:'id',Designator:'designator',Component:'device',Footprint:'footprint',X:'x',Y:'y',Rotation:'rotation',Layer:'layer',PrimitiveLock:'locked',PadNumber:'number',Net:'net',Pad:'pad_shape',Hole:'hole',Metallization:'metallization',PadType:'pad_type',SpecialPad:'special_pad',StartX:'x1',StartY:'y1',EndX:'x2',EndY:'y2',LineWidth:'width',HoleDiameter:'hole',Diameter:'diameter',ViaType:'viaType',Polygon:'polygon'};
    const r={};for (const [getter,key] of Object.entries(map))r['getState_'+getter]=()=>o[key];
    if(o.pads)r.getAllPins=async()=>o.pads.map(primitive);
    return r;
  };
  f.source=()=>JSON.stringify({type:"DOCHEAD",ticket:0,id:"0123456789abcdef"})+"||"+
    JSON.stringify({uuid:"pcb",docType:"PCB"})+"|\n"+
    JSON.stringify({type:"DATA",ticket:1,id:"fedcba9876543210"})+"||"+JSON.stringify(f.board)+"|";
  f.api={
    dmt_SelectControl:{getCurrentDocumentInfo:async()=>f.focus},
    dmt_Project:{getCurrentProjectInfo:async()=>({uuid:'project'}),waitForReady:async()=>{f.calls.push('wait-ready');return true;}},
    sys_FileManager:{getDocumentSource:async()=>f.source()},
    pcb_Layer:{getAllLayers:async()=>structuredClone(f.board.layers)},
    pcb_Net:{getAllNetsName:async()=>[...f.board.nets]},
    pcb_PrimitiveComponent:{
      getAll:async()=>f.board.components.map(primitive),
      get:async id=>primitive(f.board.components.find(c=>c.id===id)),
      create:async(footprint,layer,x,y,rotation)=>{const o={id:'component'+f.board.components.length,designator:'',x,y,rotation,layer,locked:false,device:undefined,footprint:{libraryUuid:footprint.libraryUuid,uuid:footprint.uuid,name:footprint.name},pads:(footprint.pad_numbers||[]).map((number,index)=>({id:'visualpad'+index,number,net:null,x:x+index,y,layer,pad_shape:['RECT',10,10],hole:null,metallization:true}))};f.calls.push('footprint');f.board.components.push(o);return primitive(o);},
      modify:async(id,pos)=>{
        f.calls.push('move');const c=f.board.components.find(c=>c.id===id),oldX=c.x,oldY=c.y,oldRotation=c.rotation;
        const rad=((pos.rotation??oldRotation)-oldRotation)*Math.PI/180;
        for(const p of c.pads){const x=p.x-oldX,y=p.y-oldY;p.x=oldX+x*Math.cos(rad)-y*Math.sin(rad)+pos.x-oldX;p.y=oldY+x*Math.sin(rad)+y*Math.cos(rad)+pos.y-oldY;}
        if(pos.layer!==undefined&&pos.layer!==c.layer){const centerX=pos.x??oldX;for(const p of c.pads){p.x=2*centerX-p.x;p.layer=pos.layer;}}
        Object.assign(c,pos);return primitive(c);
      }
    },
    lib_Footprint:{get:async(uuid,libraryUuid)=>{f.calls.push('resolve-footprint');f.footprintLookups.push({uuid,libraryUuid});return {uuid,libraryUuid:libraryUuid??'a'.repeat(32),name:'fixture-footprint',pad_numbers:['1','2']};}},
    pcb_PrimitiveLine:{
      create:async(net,layer,x1,y1,x2,y2,width)=>{
        f.calls.push('line');const o={id:'line'+f.board.lines.length,net,layer,x1,y1,x2,y2,width};f.board.lines.push(o);return primitive(o);
      },get:async id=>primitive(f.board.lines.find(l=>l.id===id))
    },
    pcb_PrimitiveVia:{
      create:async(net,x,y,hole,diameter,viaType)=>{
        f.calls.push('via');const o={id:'via'+f.board.vias.length,net,x,y,hole,diameter,viaType};f.board.vias.push(o);return primitive(o);
      },get:async id=>primitive(f.board.vias.find(v=>v.id===id))
    },
    pcb_PrimitivePolyline:{
      create:async(net,layer,polygon,width)=>{f.calls.push('outline');const o={id:'outline'+f.board.outlines.length,net,layer,polygon,width};f.board.outlines.push(o);return primitive(o);},
      modify:async(id,props)=>{f.calls.push('outline-modify');const o=f.board.outlines.find(o=>o.id===id);if(!o)return undefined;Object.assign(o,props);return primitive(o);},
      get:async id=>primitive(f.board.outlines.find(o=>o.id===id)),
      getAll:async(net,layer)=>f.board.outlines.filter(o=>layer===undefined||o.layer===layer).map(primitive)
    },
    pcb_MathPolygon:{createPolygon:source=>({getSource:()=>source})},
    sys_Math:{rotate:(points,angle,cx,cy)=>{const rad=angle*Math.PI/180;return points.map(p=>({x:cx+(p.x-cx)*Math.cos(rad)-(p.y-cy)*Math.sin(rad),y:cy+(p.x-cx)*Math.sin(rad)+(p.y-cy)*Math.cos(rad)}));}},
    pcb_Document:{
      beginCommandGroup:async()=>{f.calls.push('begin');f.backup=structuredClone(f.board);return {groupId:'g1'};},
      commitCommandGroup:async()=>{f.calls.push('commit');return true;},
      rollbackCommandGroup:async()=>{f.calls.push('rollback');f.board=structuredClone(f.backup);return true;},
      save:async()=>{f.calls.push('save');return true;},
      startAutoRouting:async(props)=>{f.calls.push('route-start');f.routeProps=props;return {jobId:'job-1'};},
      getAutoJobStatus:async id=>({ ...f.jobStatus,jobId:id }),
      getAutoJobLog:async()=>({logs:[],progress:{progress:0.4,routabitity:0.8}}),
      getRatlines:async({cursor,limit})=>{const start=cursor?Number(cursor):0,items=f.ratlines.slice(start,start+limit),next=start+items.length;return {items,hasMore:next<f.ratlines.length,...(next<f.ratlines.length?{nextCursor:String(next)}:{})};},
      cancelAutoJob:async()=>true
    }
  };
  f.apply=ops=>run('apply_drawing_batch',f.api,{operations:ops,plan_id:'a'.repeat(32),expected_source_sha256:sha(f.source()),
    constraints:{units:'mil',source:'test fixture source geometry',region:[-1000,-1000,1000,1000],min_trace_width:1,min_hole:1,min_annular_ring:1}});
  f.applyPlacement=ops=>run('apply_drawing_batch',f.api,{operations:ops,operation_profile:'placement_candidate',
    placement_candidate_id:'c'.repeat(20),expected_component_ids:f.board.components.map(component=>component.id),
    plan_id:'a'.repeat(32),expected_source_sha256:sha(f.source()),
    constraints:{units:'mil',source:'test fixture source geometry',region:[-1000,-1000,1000,1000],min_trace_width:1,min_hole:1,min_annular_ring:1}});
  return f;
}
function fullPlacementOperations(f,count=34) {
  const source=f.board.components[0];
  while(f.board.components.length<count){
    const index=f.board.components.length+1;
    f.board.components.push({...structuredClone(source),id:`c${index}`,designator:`U${index}`,
      x:100+index,y:100+index,
      pads:source.pads.map((pad,padIndex)=>({...structuredClone(pad),id:`p${index}-${padIndex}`,x:95+index,y:100+index}))});
  }
  return f.board.components.map((component,index)=>{
    const operation={kind:'place_on_layer',component_id:component.id,
      x:200+index,y:300+index,rotation:0,layer:1};
    operation.expected_pad_positions=expectedPadPositions(component,operation);
    return operation;
  });
}
function expectedPadPositions(component,operation) {
  const delta=(operation.rotation-component.rotation)*Math.PI/180;
  const cosine=Math.cos(delta),sine=Math.sin(delta);
  return component.pads.map((pad,index)=>{
    const dx=pad.x-component.x,dy=pad.y-component.y;
    let x=dx*cosine-dy*sine,y=dx*sine+dy*cosine;
    if(operation.layer!==component.layer)x=-x;
    const shape=pad.pad_shape?.[0];
    const geometry={shape,size_mil:[pad.pad_shape?.[1],pad.pad_shape?.[2]].map(Number).sort((a,b)=>a-b),
      hole_diameter_mil:pad.hole?.[1]??null,metallization:pad.metallization===true};
    return {source_pad_id:`source-${component.designator}-${index}`,native_pad_id:pad.id,number:pad.number??null,
      x:operation.x+x,y:operation.y+y,geometry};
  });
}
function addCopperPourReadback(f) {
  const row={id:'pour-1',layer:1,net:'GND',name:'GND',fills:[{fill:true}]};
  const rows=[row];
  f.api.pcb_PrimitivePour={getAll:async()=>rows.map(pour=>({
    getState_PrimitiveId:()=>pour.id,getState_Layer:()=>pour.layer,getState_Net:()=>pour.net,
    getState_PourName:()=>pour.name,
    getCopperRegion:async()=>({getState_PourPrimitiveId:()=>pour.id,getState_PourFills:()=>pour.fills})
  }))};
  return row;
}
const move={kind:'move',component_id:'c1',x:200,y:300};
const line={kind:'line',net:'GND',layer:15,x1:10,y1:20,x2:40,y2:20,width:6};
const via={kind:'via',net:'GND',x:40,y:20,hole:12,diameter:24};
const place={kind:'place',component_id:'c1',x:200,y:300,rotation:0};
const outline={kind:'outline',points:[[0,0],[400,0],[400,600],[0,600],[0,0]],width:2};
const replacementOutline={kind:'replace_outline',primitive_id:'outline0',points:[[0,0],[400,0],[400,600],[0,600],[0,0]],width:2};

function schematicImportFixture(options={}) {
  const project={uuid:'project'},sourceBoard={name:'reference',parentProjectUuid:'project',
    pcb:{uuid:'source-pcb',name:'source-pcb'},schematic:{uuid:'source-sch',name:'source-sch',page:[{uuid:'source-page',name:'P1'}]}};
  const state={boards:[sourceBoard],focus:null,components:[],lines:[],vias:[],outlines:[],standalonePads:[],imported:false,
    savedFiles:{},componentReadCount:0};
  const schematicNetlist={projectId:'project',components:{
    R1:{props:{Designator:'R1','Unique ID':'uid-1','Convert to PCB':'yes',Device:'device-1',Footprint:'footprint-1'},
      pinInfoMap:{1:{number:'1',net:'GND'},2:{number:'2',net:'VCC'}}},
    PCB1:{props:{Designator:'PCB1','Unique ID':'uid-pcb-marker','Convert to PCB':'no',Device:'device-pcb-marker',Footprint:''},
      pinInfoMap:{}},
    SBREV1:{props:{Designator:'SBREV1','Unique ID':'uid-revision-marker','Convert to PCB':'no',Device:'device-revision-marker',Footprint:''},
      pinInfoMap:{}},
    VARIANT1:{props:{Designator:'VARIANT1','Unique ID':'uid-variant-marker','Convert to PCB':'no',Device:'device-variant-marker',Footprint:''},
      pinInfoMap:{}}
  }};
  const pcbNetlist=()=>({projectId:'project',components:state.components.length?{
    UNIQUE1:{props:{Designator:'R1','Unique ID':'uid-1',Device:'device-1',Footprint:'footprint-1'},
      pinInfoMap:{1:{number:'1',net:'GND'},2:{number:'2',net:'VCC'}}}
  }:{}});
  const pin=(id,number,net,noConnected=false)=>({
    getState_PrimitiveId:()=>id,getState_PinNumber:()=>number,getState_PinName:()=>`PIN${number}`,
    getState_NoConnected:()=>noConnected,getState_PadNumber:()=>number,getState_Net:()=>net,
    getState_ParentComponentPrimitiveId:()=> 'component-1',getState_PadType:()=>0,
    getState_Pad:()=>['RECT',20,20],getState_Hole:()=>null,getState_Metallization:()=>false,
    getState_SpecialPad:()=>undefined,getState_X:()=>Number(number)*10,getState_Y:()=>20,getState_Layer:()=>1
  });
  const sourcePins=[pin('sch-pin-1','1','GND'),pin('sch-pin-2','2','VCC')];
  const schematicComponent={getState_PrimitiveId:()=> 'sch-component',getState_Designator:()=> 'R1',
    getState_UniqueId:()=> 'uid-1',getAllPins:async()=>sourcePins};
  const livePads=[pin('pad-1','1','GND'),pin('pad-2','2','VCC')];
  const liveComponent={getState_PrimitiveId:()=> 'component-1',getState_Designator:()=> 'R1',
    getState_UniqueId:()=> 'uid-1',getState_Component:()=>({libraryUuid:'project-library',uuid:{uuid:'device-1'}}),
    getState_Footprint:()=>({libraryUuid:'project-library',uuid:'footprint-1'}),
    getAllPins:async()=>livePads};
  const sourceFor=uuid=>JSON.stringify({type:'DOCHEAD'})+'||'+JSON.stringify({uuid,docType:uuid==='fresh-pcb'?'PCB':'SCH_PAGE',updateTime:1,client:'test',version:'4.1.100'})+'|\n';
  const netlistFile=value=>new Blob([JSON.stringify(value)],{type:'application/json'});
  const api={
    dmt_Project:{getCurrentProjectInfo:async()=>project,waitForReady:async()=>true},
    dmt_Board:{getAllBoardsInfo:async()=>state.boards,createBoard:async schematicUuid=>{
      const board={name:'layout',parentProjectUuid:'project',schematic:{uuid:schematicUuid,name:'layout-sch',page:[{uuid:'layout-page',name:'P1'}]}};
      state.boards.push(board);return board.name;
    }},
    dmt_Pcb:{getAllPcbsInfo:async()=>state.boards.filter(board=>board.pcb).map(board=>({uuid:board.pcb.uuid,parentProjectUuid:'project'})),
      createPcb:async()=>{const board=state.boards.find(item=>item.name==='layout');board.pcb={uuid:'fresh-pcb',name:'fresh-pcb'};return 'fresh-pcb';}},
    dmt_Schematic:{copySchematic:async()=> 'layout-sch',getAllSchematicsInfo:async()=>[
      {uuid:'source-sch',parentProjectUuid:'project'},{uuid:'layout-sch',parentProjectUuid:'project'}]},
    dmt_EditorControl:{openDocument:async uuid=>{state.focus=uuid;return `tab-${uuid}`;},activateDocument:async()=>true,
      waitForDocumentReady:async()=>true},
    dmt_SelectControl:{getCurrentDocumentInfo:async()=>({uuid:state.focus,parentProjectUuid:'project',
      documentType:state.focus==='fresh-pcb'?3:1})},
    pcb_Document:{importChanges:async(uuid,force)=>{
      state.imported=true;state.components=[liveComponent];
      assert.equal(uuid,'layout-sch');assert.equal(force,true);return options.importResult??true;
    },save:async()=>options.saveResult??true},
    pcb_PrimitiveComponent:{getAll:async()=>{
      if(state.imported)state.componentReadCount++;
      if(options.partialImport&&state.componentReadCount>1)return [];
      return state.components;
    }},
    pcb_PrimitivePad:{getAll:async()=>state.standalonePads},
    sch_PrimitiveComponent:{getAll:async()=>[schematicComponent]},
    pcb_PrimitiveLine:{getAll:async()=>state.lines},pcb_PrimitiveVia:{getAll:async()=>state.vias},
    pcb_PrimitivePolyline:{getAll:async(_net,layer)=>layer===11?state.outlines:[]},
    pcb_ManufactureData:{getNetlistFile:async()=>netlistFile(pcbNetlist())},
    sch_ManufactureData:{getNetlistFile:async()=>{
      state.schematicNetlistReads=(state.schematicNetlistReads||0)+1;
      if(options.schematicChangesAfterFirstRead&&state.schematicNetlistReads>1){
        return netlistFile({...schematicNetlist,components:{...schematicNetlist.components,
          R1:{...schematicNetlist.components.R1,pinInfoMap:{
            1:{number:'1',net:'GND'},2:{number:'2',net:'CHANGED'}
          }}}});
      }
      return netlistFile(schematicNetlist);
    }},
    lib_Device:{get:async uuid=>uuid==='device-1'?{uuid:'device-1',name:'R0603',libraryUuid:'project-library',
      association:{footprintUuid:'footprint-1',footprint:{uuid:'footprint-1',libraryUuid:'project-library'}}}:undefined},
    lib_Footprint:{get:async uuid=>uuid==='footprint-1'?{uuid:'footprint-1',name:'R0603',libraryUuid:'project-library'}:undefined},
    lib_LibrariesList:{getProjectLibraryUuid:async()=>'project-library',getSystemLibraryUuid:async()=>'system-library'},
    pcb_Net:{getAllNetsName:async()=>['GND','VCC']},
    sys_FileManager:{getDocumentSource:async()=>sourceFor(state.focus)},
    sys_FileSystem:{saveFileToFileSystem:async(uri,file)=>{state.savedFiles[uri]=await file.text();return true;}},
    sys_Environment:{getEditorCurrentVersion:()=> '4.1.100'}
  };
  return {api,state,sourceNetlist:schematicNetlist};
}

function schematicConnectivitySignature(netlist) {
  const compareText=(left,right)=>left<right?-1:left>right?1:0;
  const components=Object.entries(netlist.components).map(([key,component])=>{
    const props=component.props;
    const pins=Object.entries(component.pinInfoMap).map(([pinKey,pin])=>[
      typeof pin.number==='string'&&pin.number?pin.number:String(pinKey),
      typeof pin.name==='string'?pin.name:null,typeof pin.net==='string'&&pin.net?pin.net:null,
      typeof pin.pinClass==='string'?pin.pinClass:null,
      typeof pin.pinDifferentialPairClass==='string'?pin.pinDifferentialPairClass:null
    ]).sort((left,right)=>compareText(JSON.stringify(left),JSON.stringify(right)));
    return [key,props.Designator,props['Unique ID'],props.Device,props.Footprint,props['Convert to PCB'],pins];
  }).sort((left,right)=>compareText(JSON.stringify(left),JSON.stringify(right)));
  return createHash('sha256').update(JSON.stringify({project_uuid:netlist.projectId,components})).digest('hex');
}

test('snapshot source digest and physical pads retain duplicate numbers',async()=>{
  const f=fixture(),r=await run('drawing_state',f.api);
  assert.equal(r.ok,true);assert.equal(r.source_sha256,sha(r.source));assert.equal(r.components[0].pads.length,2);assert.deepEqual(f.calls,[]);
});
test('drawing snapshot normalizes the Pro pad-hole getter against exact native PCB source units',async()=>{
  const f=fixture();
  f.board.components[0].pads[0].id='c1p1';
  f.board.components[0].pads[0].hole=['ROUND',10.8267716425,10.8267716425];
  f.api.lib_LibrariesList={getProjectLibraryUuid:async()=>"project",getSystemLibraryUuid:async()=>"system"};
  f.api.lib_Footprint.getDocumentSource=async()=>JSON.stringify({type:"DOCHEAD"})+"||"+
    JSON.stringify({docType:"FOOTPRINT",uuid:"fixture-footprint"})+"|\n"+
    JSON.stringify({type:"PAD",id:"p1"})+"||"+JSON.stringify({hole:{holeType:"ROUND",width:108.267716425,height:108.267716425}})+"|\n"+
    JSON.stringify({type:"PAD",id:"p2"})+"||"+JSON.stringify({hole:null})+"|\n";

  const result=await run('drawing_state',f.api);

  assert.equal(result.ok,true,JSON.stringify(result));
  assert.deepEqual(result.components[0].pads[0].hole,['ROUND',108.267716425]);
  assert.deepEqual(result.components[0].pads[1].hole,null);
});
test('drawing snapshot rejects pad-hole getter dimensions that disagree with native PCB source',async()=>{
  const f=fixture();
  f.board.components[0].pads[0].hole=['ROUND',8,8];
  f.api.lib_LibrariesList={getProjectLibraryUuid:async()=>"project",getSystemLibraryUuid:async()=>"system"};
  f.api.lib_Footprint.getDocumentSource=async()=>JSON.stringify({type:"DOCHEAD"})+"||"+
    JSON.stringify({docType:"FOOTPRINT",uuid:"fixture-footprint"})+"|\n"+
    JSON.stringify({type:"PAD",id:"p1"})+"||"+JSON.stringify({hole:{holeType:"ROUND",width:108.267716425,height:108.267716425}})+"|\n"+
    JSON.stringify({type:"PAD",id:"p2"})+"||"+JSON.stringify({hole:null})+"|\n";

  const result=await run('drawing_state',f.api);

  assert.equal(result.ok,false);
  assert.match(result.reason,/Pad hole getter units do not match/);
});
test('reference importer targets a named new account project and reports source Boards',async()=>{
  const calls=[];let current=null;
  const api={
    sys_Environment:{isClient:()=>true,isJLCEDAProEdition:()=>true,getUserInfo:()=>({uuid:'user'})},
    dmt_Team:{getAllTeamsInfo:async()=>[{name:'个人',uuid:'personal-team'}]},
    dmt_Project:{getCurrentProjectInfo:async()=>current,openProject:async id=>{calls.push(['open',id]);current={uuid:id};return true;},waitForReady:async()=>true},
    dmt_Board:{getAllBoardsInfo:async()=>[{name:'source',parentProjectUuid:'new-project',pcb:{uuid:'source-pcb',name:'PCB'},schematic:{uuid:'source-sch',name:'SCH'}}]},
    sys_FileSystem:{readFileFromFileSystem:async path=>new File(['zip'],path.split('\\').pop())},
    sys_FileManager:{importProjectByProjectFile:async(file,type,props,destination)=>{calls.push(['import',type,props,destination]);return {uuid:'new-project',friendlyName:'Reference'};}}
  };
  const result=await runStandalone('import_reference_project',api,{source_path:'D:\\refs\\case.zip',file_type:'KiCad',project_slug:'rp2040-minimal',project_friendly_name:'RP2040 reference',destination:'new_user_project'});
  assert.equal(result.ok,true,JSON.stringify(result));assert.equal(result.destination,'new_user_project');assert.equal(result.cloud_upload,true);
  assert.deepEqual(result.boards,[{board_name:'source',pcb_uuid:'source-pcb',pcb_name:'PCB',schematic_uuid:'source-sch',schematic_name:'SCH'}]);
  assert.deepEqual(calls.map(item=>item[0]),['import','open']);
  assert.equal(calls[0][3].operation,'New Project');assert.equal(calls[0][3].newProjectName,'rp2040-minimal');
  assert.equal(calls[0][3].newProjectOwnerTeamUuid,'personal-team');
  assert.deepEqual(calls[0][2],{importOption:'ImportDocument',associateFootprint:true,associate3DModel:false});
  assert.equal(calls[0][2].associateFootprint,true);
});
test('reference importer marks a missing UUID after submission as an unknown project outcome',async()=>{
  let opened=0,submitted=0;
  const api={
    sys_Environment:{isClient:()=>true,isJLCEDAProEdition:()=>true,getUserInfo:()=>({uuid:'user'})},
    dmt_Team:{getAllTeamsInfo:async()=>[{name:'个人',uuid:'personal-team'}]},
    dmt_Project:{getCurrentProjectInfo:async()=>undefined,openProject:async()=>{opened++;return true;},waitForReady:async()=>true},
    dmt_Board:{getAllBoardsInfo:async()=>[]},
    sys_FileSystem:{readFileFromFileSystem:async path=>new File(['zip'],path.split('\\').pop())},
    sys_FileManager:{importProjectByProjectFile:async()=>{submitted++;return undefined;}}
  };
  const result=await runStandalone('import_reference_project',api,{source_path:'D:\\refs\\case.zip',
    file_type:'KiCad',project_slug:'rp2040-minimal',project_friendly_name:'RP2040 reference',destination:'new_user_project'});
  assert.equal(result.status,'outcome_unknown');
  assert.equal(result.import_submitted,true);assert.equal(result.source_project_may_exist,true);
  assert.equal(result.outcome_unknown,true);assert.equal(submitted,1);assert.equal(opened,0);
});
function sourceSignatureForTest(netlist) {
  const compareText=(left,right)=>left<right?-1:left>right?1:0;
  const components=Object.entries(netlist.components).map(([key,component])=>{
    const props=component.props;
    const pins=Object.entries(component.pinInfoMap).map(([pinKey,pin])=>[
      typeof pin.number==='string'&&pin.number?pin.number:String(pinKey),
      typeof pin.name==='string'?pin.name:null,typeof pin.net==='string'&&pin.net?pin.net:null,
      typeof pin.pinClass==='string'?pin.pinClass:null,
      typeof pin.pinDifferentialPairClass==='string'?pin.pinDifferentialPairClass:null
    ]).sort((left,right)=>compareText(JSON.stringify(left),JSON.stringify(right)));
    return [key,props.Designator,props['Unique ID'],props.Device,props.Footprint,props['Convert to PCB'],pins];
  }).sort((left,right)=>compareText(JSON.stringify(left),JSON.stringify(right)));
  return createHash('sha256').update(JSON.stringify({project_uuid:netlist.projectId,components})).digest('hex');
}

test('Board creation imports once, waits for the exact full inventory, and saves before separate validation',async()=>{
  const {api,state,sourceNetlist}=schematicImportFixture();
  const signature=sourceSignatureForTest(sourceNetlist);
  const result=await runStandalone('create_board_from_schematic',api,{expected_project_uuid:'project',
    source_board_name:'reference',source_pcb_uuid:'source-pcb',schematic_uuid:'source-sch',
    expected_component_count:1,expected_schematic_component_count:4,
    expected_pin_count:2,expected_connectivity_signature_sha256:signature});
  assert.equal(result.ok,true,JSON.stringify(result));assert.equal(result.status,'imported_pending_validation');
  assert.equal(result.pcb_uuid,'fresh-pcb');assert.equal(result.layout_ready_for_placement,false);
  assert.equal(result.expected_component_count,1);assert.equal(result.expected_pin_count,2);
  assert.equal(result.schematic_component_count,4);assert.equal(result.expected_schematic_component_count,4);
  assert.equal(result.import_returned,true);assert.equal(result.import_save.returned_true,true);
  assert.equal(result.imported_schematic_connectivity_signature_sha256,signature);
  assert.equal(state.componentReadCount>=3,true,'the complete component inventory is sampled until stable');
});
test('Board creation rejects early partial component readback instead of reporting success',async()=>{
  const {api,sourceNetlist}=schematicImportFixture({partialImport:true});
  const signature=sourceSignatureForTest(sourceNetlist);
  const originalSetTimeout=global.setTimeout;global.setTimeout=callback=>originalSetTimeout(callback,0);
  let result;
  try{result=await runStandalone('create_board_from_schematic',api,{expected_project_uuid:'project',
    source_board_name:'reference',source_pcb_uuid:'source-pcb',schematic_uuid:'source-sch',
    expected_component_count:1,expected_schematic_component_count:4,
    expected_pin_count:2,expected_connectivity_signature_sha256:signature});}
  finally{global.setTimeout=originalSetTimeout;}
  assert.equal(result.ok,false);assert.equal(result.status,'partial');
  assert.equal(result.expected_component_count,1);assert.equal(result.import_returned,true);
});
test('Board creation records importChanges false without retrying',async()=>{
  const {api,state,sourceNetlist}=schematicImportFixture({importResult:false});
  const result=await runStandalone('create_board_from_schematic',api,{expected_project_uuid:'project',
    source_board_name:'reference',source_pcb_uuid:'source-pcb',schematic_uuid:'source-sch',
    expected_component_count:1,expected_schematic_component_count:4,expected_pin_count:2,
    expected_connectivity_signature_sha256:sourceSignatureForTest(sourceNetlist)});
  assert.equal(result.ok,false);assert.equal(result.status,'partial');assert.equal(state.imported,true);
});
test('new Board creation rejects a source PCB whose Board has no associated schematic',async()=>{
  const calls=[];
  const source={name:'reference',parentProjectUuid:'project',pcb:{uuid:'source-pcb'},schematic:undefined};
  const api={
    dmt_Project:{getCurrentProjectInfo:async()=>({uuid:'project'}),openProject:async()=>true,waitForReady:async()=>true},
    dmt_Board:{getAllBoardsInfo:async()=>[source],createBoard:async()=>{calls.push('createBoard');return 'layout';}},
    dmt_Pcb:{getAllPcbsInfo:async()=>[{uuid:'source-pcb',parentProjectUuid:'project'}],createPcb:async()=>{calls.push('createPcb');return 'fresh-pcb';}},
    dmt_Schematic:{getAllSchematicsInfo:async()=>[{uuid:'source-sch',parentProjectUuid:'project'}],
      copySchematic:async()=>{calls.push('copySchematic');return 'layout-sch';}},
    dmt_EditorControl:{openDocument:async()=>undefined,activateDocument:async()=>true,waitForDocumentReady:async()=>true},
    dmt_SelectControl:{getCurrentDocumentInfo:async()=>null},pcb_Document:{importChanges:async()=>false,save:async()=>true},
    pcb_PrimitiveComponent:{getAll:async()=>[]},pcb_PrimitiveLine:{getAll:async()=>[]},pcb_PrimitiveVia:{getAll:async()=>[]},
    pcb_PrimitivePolyline:{getAll:async()=>[]},pcb_Net:{getAllNetsName:async()=>[]},
    pcb_ManufactureData:{getNetlistFile:async()=>undefined},sch_ManufactureData:{getNetlistFile:async()=>undefined},
    sys_FileManager:{getDocumentSource:async()=>undefined},sys_FileSystem:{saveFileToFileSystem:async()=>false},
    pcb_PrimitivePad:{getAll:async()=>[]},sch_PrimitiveComponent:{getAll:async()=>[]}
  };
  const result=await runStandalone('create_board_from_schematic',api,{expected_project_uuid:'project',
    source_board_name:'reference',source_pcb_uuid:'source-pcb',schematic_uuid:'source-sch',
    expected_component_count:1,expected_schematic_component_count:1,
    expected_pin_count:1,expected_connectivity_signature_sha256:'a'.repeat(64)});
  assert.equal(result.ok,false);assert.equal(result.status,'target_mismatch');
  assert.deepEqual(calls,[]);
});
test('layout recovery never retries importChanges without an explicit schematic UUID',async()=>{
  const calls=[],project={uuid:'project'};
  const source={name:'reference',parentProjectUuid:'project',pcb:{uuid:'source-pcb'},schematic:{uuid:'source-sch'}};
  const target={name:'layout',parentProjectUuid:'project',schematic:{uuid:'layout-sch'}};
  let focus=null,importCalls=0;
  const component={getState_PrimitiveId:()=> 'c1'};
  const pcbs=()=>[{uuid:'source-pcb',parentProjectUuid:'project'},...(target.pcb?[{uuid:'fresh-pcb',parentProjectUuid:'project'}]:[])];
  const api={
    dmt_Project:{getCurrentProjectInfo:async()=>project,openProject:async()=>true,waitForReady:async()=>true},
    dmt_Board:{getAllBoardsInfo:async()=>[source,target],createBoard:async()=>undefined},
    dmt_Pcb:{getAllPcbsInfo:async()=>pcbs(),createPcb:async boardName=>{calls.push(['createPcb',boardName]);target.pcb={uuid:'fresh-pcb'};return 'fresh-pcb';}},
    dmt_Schematic:{getAllSchematicsInfo:async()=>[{uuid:'source-sch',parentProjectUuid:'project'},{uuid:'layout-sch',parentProjectUuid:'project'}]},
    dmt_EditorControl:{openDocument:async id=>{calls.push(['open',id]);focus=id;return 'tab';},activateDocument:async()=>true,waitForDocumentReady:async()=>true},
    dmt_SelectControl:{getCurrentDocumentInfo:async()=>({uuid:focus,parentProjectUuid:'project',documentType:3})},
    pcb_Document:{importChanges:async(...args)=>{calls.push(['importChanges',...args]);importCalls++;return false;}},
    pcb_PrimitiveComponent:{getAll:async()=>[]},
    pcb_PrimitiveLine:{getAll:async()=>[]},pcb_PrimitiveVia:{getAll:async()=>[]},
    pcb_PrimitivePolyline:{getAll:async()=>[]},pcb_Net:{getAllNetsName:async()=>['GND']}
  };
  const result=await runStandalone('initialize_layout_board',api,{expected_project_uuid:'project',
    source_board_name:'reference',source_pcb_uuid:'source-pcb',source_schematic_uuid:'source-sch',
    layout_board_name:'layout',layout_schematic_uuid:'layout-sch'});
  assert.equal(result.ok,false,JSON.stringify(result));assert.equal(result.status,'partial');
  assert.equal(result.layout_pcb_uuid,'fresh-pcb');assert.equal(result.layout_pcb_created,true);
  assert.equal(importCalls,1);
  assert.deepEqual(result.import_results,[{explicit_schematic_uuid:true,force:true,result:false}]);
  assert.deepEqual(calls,[['createPcb','layout'],['open','fresh-pcb'],['importChanges','layout-sch',true]]);
});
test('layout recovery rejects a source Board with no exact schematic association',async()=>{
  let pcbCreates=0;
  const source={name:'reference',parentProjectUuid:'project',pcb:{uuid:'source-pcb'}};
  const target={name:'layout',parentProjectUuid:'project',schematic:{uuid:'layout-sch'}};
  const api={
    dmt_Project:{getCurrentProjectInfo:async()=>({uuid:'project'}),openProject:async()=>true,waitForReady:async()=>true},
    dmt_Board:{getAllBoardsInfo:async()=>[source,target],createBoard:async()=>undefined},
    dmt_Pcb:{getAllPcbsInfo:async()=>[{uuid:'source-pcb',parentProjectUuid:'project'}],createPcb:async()=>{pcbCreates++;return 'fresh-pcb';}},
    dmt_Schematic:{getAllSchematicsInfo:async()=>[{uuid:'source-sch',parentProjectUuid:'project'},{uuid:'layout-sch',parentProjectUuid:'project'}]},
    dmt_EditorControl:{openDocument:async()=>undefined,activateDocument:async()=>true,waitForDocumentReady:async()=>true},
    dmt_SelectControl:{getCurrentDocumentInfo:async()=>null},pcb_Document:{importChanges:async()=>false},
    pcb_PrimitiveComponent:{getAll:async()=>[]},pcb_PrimitiveLine:{getAll:async()=>[]},pcb_PrimitiveVia:{getAll:async()=>[]},
    pcb_PrimitivePolyline:{getAll:async()=>[]},pcb_Net:{getAllNetsName:async()=>[]}
  };
  const result=await runStandalone('initialize_layout_board',api,{expected_project_uuid:'project',
    source_board_name:'reference',source_pcb_uuid:'source-pcb',source_schematic_uuid:'source-sch',
    layout_board_name:'layout',layout_schematic_uuid:'layout-sch'});
  assert.equal(result.ok,false);assert.equal(result.status,'target_mismatch');assert.equal(pcbCreates,0);
});
test('layout recovery refuses to create another PCB when the target Board is already populated',async()=>{
  let createCalls=0;
  const source={name:'reference',parentProjectUuid:'project',pcb:{uuid:'source-pcb'},schematic:{uuid:'source-sch'}};
  const target={name:'layout',parentProjectUuid:'project',pcb:{uuid:'existing-pcb'},schematic:{uuid:'layout-sch'}};
  const api={
    dmt_Project:{getCurrentProjectInfo:async()=>({uuid:'project'}),openProject:async()=>true,waitForReady:async()=>true},
    dmt_Board:{getAllBoardsInfo:async()=>[source,target],createBoard:async()=>undefined},
    dmt_Pcb:{getAllPcbsInfo:async()=>[{uuid:'source-pcb',parentProjectUuid:'project'},{uuid:'existing-pcb',parentProjectUuid:'project'}],createPcb:async()=>{createCalls++;return 'duplicate';}},
    dmt_Schematic:{getAllSchematicsInfo:async()=>[{uuid:'source-sch',parentProjectUuid:'project'},{uuid:'layout-sch',parentProjectUuid:'project'}]},
    dmt_EditorControl:{openDocument:async()=>undefined,activateDocument:async()=>true,waitForDocumentReady:async()=>true},
    dmt_SelectControl:{getCurrentDocumentInfo:async()=>null},
    pcb_Document:{importChanges:async()=>false},pcb_PrimitiveComponent:{getAll:async()=>[]},
    pcb_PrimitiveLine:{getAll:async()=>[]},pcb_PrimitiveVia:{getAll:async()=>[]},
    pcb_PrimitivePolyline:{getAll:async()=>[]},pcb_Net:{getAllNetsName:async()=>[]}
  };
  const result=await runStandalone('initialize_layout_board',api,{expected_project_uuid:'project',
    source_board_name:'reference',source_pcb_uuid:'source-pcb',source_schematic_uuid:'source-sch',
    layout_board_name:'layout',layout_schematic_uuid:'layout-sch'});
  assert.equal(result.ok,false);assert.equal(result.status,'target_mismatch');assert.equal(createCalls,0);
});
test('layout recovery opens only the registered project in a blank session',async()=>{
  const calls=[],project={uuid:'registered-project'};
  const source={name:'reference',parentProjectUuid:'registered-project',pcb:{uuid:'source-pcb'},schematic:{uuid:'source-sch'}};
  const target={name:'layout',parentProjectUuid:'registered-project',schematic:{uuid:'layout-sch'}};
  let selected=null,focus=null,imported=false;
  const component={getState_PrimitiveId:()=> 'c1'};
  const api={
    dmt_Project:{getCurrentProjectInfo:async()=>selected,openProject:async uuid=>{calls.push(['openProject',uuid]);selected=project;return true;},waitForReady:async()=>true},
    dmt_Board:{getAllBoardsInfo:async()=>[source,target],createBoard:async()=>undefined},
    dmt_Pcb:{getAllPcbsInfo:async()=>[{uuid:'source-pcb',parentProjectUuid:'registered-project'},...(target.pcb?[{uuid:'fresh-pcb',parentProjectUuid:'registered-project'}]:[])],createPcb:async name=>{calls.push(['createPcb',name]);target.pcb={uuid:'fresh-pcb'};return 'fresh-pcb';}},
    dmt_Schematic:{getAllSchematicsInfo:async()=>[{uuid:'source-sch',parentProjectUuid:'registered-project'},{uuid:'layout-sch',parentProjectUuid:'registered-project'}]},
    dmt_EditorControl:{openDocument:async uuid=>{calls.push(['open',uuid]);focus=uuid;return 'tab';},activateDocument:async()=>true,waitForDocumentReady:async()=>true},
    dmt_SelectControl:{getCurrentDocumentInfo:async()=>({uuid:focus,parentProjectUuid:'registered-project',documentType:3})},
    pcb_Document:{importChanges:async(...args)=>{calls.push(['importChanges',...args]);imported=true;return true;}},
    pcb_PrimitiveComponent:{getAll:async()=>imported?[component]:[]},
    pcb_PrimitiveLine:{getAll:async()=>[]},pcb_PrimitiveVia:{getAll:async()=>[],},
    pcb_PrimitivePolyline:{getAll:async()=>[]},pcb_Net:{getAllNetsName:async()=>['GND']}
  };
  const result=await runStandalone('initialize_layout_board',api,{expected_project_uuid:'registered-project',
    source_board_name:'reference',source_pcb_uuid:'source-pcb',source_schematic_uuid:'source-sch',
    layout_board_name:'layout',layout_schematic_uuid:'layout-sch'});
  assert.equal(result.ok,true,JSON.stringify(result));assert.equal(result.layout_pcb_created,true);
  assert.deepEqual(calls,[['openProject','registered-project'],['createPcb','layout'],['open','fresh-pcb'],['importChanges','layout-sch',true]]);
});
test('layout recovery supports vendor CLI force note while checking the exact copied schematic',async()=>{
  let componentCount=0,selectedUuid=null,importCall=[];
  const source={name:'reference',parentProjectUuid:'project',pcb:{uuid:'source-pcb'},schematic:{uuid:'source-sch'}};
  const target={name:'layout',parentProjectUuid:'project',schematic:{uuid:'layout-sch',page:[{uuid:'layout-page'}]}};
  const netlist={projectId:'project',components:{UID1:{props:{Designator:'R1','Unique ID':'UID1',
    'Convert to PCB':'yes',Device:'device-1',Footprint:'footprint-1'},
    pinInfoMap:{'1':{number:'1',net:'GND'}}}}};
  const signature=createHash('sha256').update(JSON.stringify({project_uuid:'project',components:[
    ['UID1','R1','UID1','device-1','footprint-1','yes',[['1',null,'GND',null,null]]]]})).digest('hex');
  const api={
    dmt_Project:{getCurrentProjectInfo:async()=>({uuid:'project'}),openProject:async()=>true,waitForReady:async()=>true},
    dmt_Board:{getAllBoardsInfo:async()=>[source,target],createBoard:async()=>undefined},
    dmt_Pcb:{getAllPcbsInfo:async()=>[{uuid:'source-pcb',parentProjectUuid:'project'},
      ...(target.pcb?[{uuid:'fresh-pcb',parentProjectUuid:'project'}]:[])],
      createPcb:async()=>{target.pcb={uuid:'fresh-pcb'};return 'fresh-pcb';}},
    dmt_Schematic:{getAllSchematicsInfo:async()=>[{uuid:'source-sch',parentProjectUuid:'project'},
      {uuid:'layout-sch',parentProjectUuid:'project'}]},
    dmt_EditorControl:{openDocument:async id=>{selectedUuid=id;return 'tab';},
      activateDocument:async()=>true,waitForDocumentReady:async()=>true},
    dmt_SelectControl:{getCurrentDocumentInfo:async()=>({uuid:selectedUuid,parentProjectUuid:'project',documentType:selectedUuid==='layout-page'?1:3})},
    sch_ManufactureData:{getNetlistFile:async()=>{const bytes=new TextEncoder().encode(JSON.stringify(netlist));return {size:bytes.byteLength,arrayBuffer:async()=>bytes.buffer};}},
    pcb_Document:{importChanges:async(...args)=>{importCall=args;componentCount=1;return true;}},
    pcb_PrimitiveComponent:{getAll:async()=>componentCount?[{getState_PrimitiveId:()=> 'c1'}]:[]},
    pcb_PrimitiveLine:{getAll:async()=>[]},pcb_PrimitiveVia:{getAll:async()=>[]},
    pcb_PrimitivePolyline:{getAll:async()=>[]},pcb_Net:{getAllNetsName:async()=>componentCount?['GND']:[]}
  };
  const result=await runStandalone('initialize_layout_board',api,{expected_project_uuid:'project',
    source_board_name:'reference',source_pcb_uuid:'source-pcb',source_schematic_uuid:'source-sch',
    layout_board_name:'layout',layout_schematic_uuid:'layout-sch',expected_component_count:1,expected_pin_count:1,
    expected_connectivity_signature_sha256:signature});
  assert.equal(result.ok,true,JSON.stringify(result));
  assert.deepEqual(importCall,['layout-sch',true]);
  assert.deepEqual(result.import_results,[{explicit_schematic_uuid:true,force:true,result:true}]);
  assert.equal(result.preimport_schematic_signature.connectivity_signature_sha256,signature);
});
test('layout recovery does not switch a nonblank session to the registered project',async()=>{
  let openCalls=0,createCalls=0;
  const api={
    dmt_Project:{getCurrentProjectInfo:async()=>({uuid:'other-project'}),openProject:async()=>{openCalls++;return true;},waitForReady:async()=>true},
    dmt_Board:{getAllBoardsInfo:async()=>[],createBoard:async()=>undefined},
    dmt_Pcb:{getAllPcbsInfo:async()=>[],createPcb:async()=>{createCalls++;return 'fresh-pcb';}},
    dmt_Schematic:{getAllSchematicsInfo:async()=>[]},
    dmt_EditorControl:{openDocument:async()=>undefined,activateDocument:async()=>true,waitForDocumentReady:async()=>true},
    dmt_SelectControl:{getCurrentDocumentInfo:async()=>null},
    pcb_Document:{importChanges:async()=>false},pcb_PrimitiveComponent:{getAll:async()=>[]},
    pcb_PrimitiveLine:{getAll:async()=>[]},pcb_PrimitiveVia:{getAll:async()=>[]},
    pcb_PrimitivePolyline:{getAll:async()=>[]},pcb_Net:{getAllNetsName:async()=>[]}
  };
  const result=await runStandalone('initialize_layout_board',api,{expected_project_uuid:'registered-project',
    source_board_name:'reference',source_pcb_uuid:'source-pcb',source_schematic_uuid:'source-sch',
    layout_board_name:'layout',layout_schematic_uuid:'layout-sch'});
  assert.equal(result.ok,false);assert.equal(result.status,'target_mismatch');
  assert.equal(openCalls,0);assert.equal(createCalls,0);
});
test('finite batch moves pads rigidly, draws inner-layer net trace and through via',async()=>{
  const f=fixture(),r=await f.apply([move,line,via]);
  assert.equal(r.ok,true);assert.equal(r.status,'completed');assert.equal(r.operation_count,3);
  assert.equal(r.drc_required,true);assert.equal(r.saved_to_native_project,false);
  assert.deepEqual(f.board.components[0].pads.map(p=>[p.id,p.x,p.y,p.net]),[['p1',195,300,'GND'],['p2',205,300,'GND']]);
  assert.equal(f.board.vias[0].viaType,0);assert.equal(r.source_sha256,sha(f.source()));
  assert.deepEqual(f.calls,['begin','move','line','via','commit']);
});
test('fresh-layout plan rotates schematic-derived components and adds an empty-layer outline',async()=>{
  const f=fixture(),r=await f.apply([place,outline]);
  assert.equal(r.ok,true,JSON.stringify(r));assert.equal(r.operation_count,2);
  assert.equal(f.board.components[0].rotation,0);
  assert.deepEqual(f.board.components[0].pads.map(p=>[Math.round(p.x),Math.round(p.y)]),[[200,305],[200,295]]);
  assert.equal(f.board.outlines.length,1);assert.equal(f.board.outlines[0].layer,11);
  assert.equal(f.board.outlines[0].polygon.getSource().length,11);
  assert.deepEqual(f.calls,['begin','move','outline','commit']);
});
test('generic layer-aware placement cannot flip a component without source-bound Pad coordinates',async()=>{
  const f=fixture();f.board.layers.push({id:2,type:'SIGNAL',layerStatus:1,locked:false});
  const result=await f.apply([{kind:'place_on_layer',component_id:'c1',x:200,y:300,rotation:0,layer:2}]);
  assert.equal(result.ok,false);
  assert.match(result.reason,/source-bound physical Pad coordinates/);
  assert.equal(f.board.components[0].layer,1);
  assert.deepEqual(f.board.components[0].pads.map(p=>[p.x,p.y,p.layer]),[[95,100,1],[105,100,1]]);
  assert.equal(f.calls.includes('begin'),false);
});
test('atomic placement rejects a flipped Pad moved to the component center',async()=>{
  const f=fixture();f.board.layers.push({id:2,type:'SIGNAL',layerStatus:1,locked:false});
  f.board.components[0].pads=[
    {id:'p1',number:'1',net:'GND',x:95,y:100,layer:1,pad_shape:['RECT',10,10],hole:null,metallization:true},
    {id:'p2',number:'2',net:'VCC',x:103,y:104,layer:1,pad_shape:['RECT',10,10],hole:null,metallization:true},
    {id:'p3',number:'3',net:'GND',x:100,y:94,layer:1,pad_shape:['RECT',10,10],hole:null,metallization:true},
  ];
  const component=f.board.components[0];
  const operation={kind:'place_on_layer',component_id:component.id,x:200,y:300,rotation:0,layer:2};
  operation.expected_pad_positions=expectedPadPositions(component,operation);
  const modify=f.api.pcb_PrimitiveComponent.modify;
  f.api.pcb_PrimitiveComponent.modify=async(...args)=>{
    const result=await modify(...args);
    f.board.components[0].pads[1].x=200;
    f.board.components[0].pads[1].y=300;
    return result;
  };

  const result=await f.applyPlacement([operation]);

  assert.equal(result.ok,false);
  assert.match(result.reason,/source-footprint pose and coordinate frame/);
  assert.equal(result.rollback,'source_verified');
  assert.equal(f.calls.filter(call=>call==='rollback').length,1);
  assert.equal(f.calls.includes('save'),false);
});
test('atomic placement profile writes the complete component inventory in one command group',async()=>{
  const f=fixture(),operations=fullPlacementOperations(f);
  f.applyPlacement=ops=>run('apply_drawing_batch',f.api,{operations:ops,operation_profile:'placement_candidate',
    placement_candidate_id:'c'.repeat(20),expected_component_ids:f.board.components.map(component=>component.id),
    plan_id:'a'.repeat(32),expected_source_sha256:sha(f.source()),
    constraints:{units:'mil',source:'test fixture source geometry',region:[-1000,-1000,1000,1000],min_trace_width:1,min_hole:1,min_annular_ring:1}});
  const result=await f.applyPlacement(operations);
  assert.equal(result.ok,true,JSON.stringify(result));
  assert.equal(result.operation_count,34);
  assert.equal(result.saved_to_native_project,true);
  assert.match(result.semantic_source_sha256,/^[0-9a-f]{64}$/);
  assert.equal(f.calls.filter(call=>call==='begin').length,1);
  assert.equal(f.calls.filter(call=>call==='move').length,34);
  assert.equal(f.calls.filter(call=>call==='commit').length,1);
  assert.equal(f.calls.filter(call=>call==='save').length,1);
});
test('atomic placement matches an oval drill through its source-bound conservative major axis',async()=>{
  const f=fixture();
  const firstPad=f.board.components[0].pads[0];
  firstPad.pad_shape=['OVAL',41.3386,57.0866];
  firstPad.hole=['ROUND',2.5591,2.5591];
  f.api.lib_LibrariesList={getProjectLibraryUuid:async()=>"project",getSystemLibraryUuid:async()=>"system"};
  f.api.lib_Footprint.getDocumentSource=async()=>JSON.stringify({type:"DOCHEAD"})+"||"+
    JSON.stringify({docType:"FOOTPRINT",uuid:"fixture-footprint"})+"|\n"+
    JSON.stringify({type:"PAD",id:"p1"})+"||"+JSON.stringify({hole:{holeType:"ROUND",width:41.3386,height:25.5906}})+"|\n"+
    JSON.stringify({type:"PAD",id:"p2"})+"||"+JSON.stringify({hole:null})+"|\n";
  const operations=fullPlacementOperations(f,1);
  operations[0].expected_pad_positions[0].geometry.hole_diameter_mil=41.3386;

  const result=await f.applyPlacement(operations);

  assert.equal(result.ok,true,JSON.stringify(result));
  assert.equal(result.status,'completed');
  assert.equal(result.saved_to_native_project,true);
  assert.equal(result.placement_readback.length,1);
  assert.deepEqual(result.placement_readback[0].pads.map(pad=>({
    id:pad.id, pad_shape:pad.pad_shape, hole:pad.hole, metallization:pad.metallization
  })),[
    {id:'p1',pad_shape:['OVAL',41.3386,57.0866],hole:['OVAL',41.3386,25.5906],metallization:true},
    {id:'p2',pad_shape:['RECT',10,10],hole:null,metallization:true}
  ]);
});
test('atomic placement matches observed Pro rectangle and equal-axis ellipse encodings',async()=>{
  const f=fixture(),[smd,pth]=f.board.components[0].pads;
  smd.pad_shape=['RECT',10,20,0];
  pth.pad_shape=['ELLIPSE',20,20];
  pth.hole=['ROUND',12];
  const operations=fullPlacementOperations(f,1);
  operations[0].expected_pad_positions[0].geometry.metallization=false;
  operations[0].expected_pad_positions[1].geometry.shape='ROUND';

  const result=await f.applyPlacement(operations);

  assert.equal(result.ok,true,JSON.stringify(result));
  assert.equal(result.placement_readback[0].pads[0].metallization,true);
  assert.deepEqual(result.placement_readback[0].pads[1].pad_shape,['ELLIPSE',20,20]);
});
test('atomic placement rejects rounded, unequal-axis, or incomplete native Pad evidence',async()=>{
  for(const [shape,geometry,change] of [
    [['RECT',10,20,1],{shape:'RECT',size_mil:[10,20]},{}],
    [['ELLIPSE',20.01,20],{shape:'ROUND',size_mil:[20,20]},{}],
    [['RECT',10,20,0],{shape:'RECT',size_mil:[10,20]},{metallization:undefined}],
    [['RECT',10,20,0],{shape:'RECT',size_mil:[10,20]},{hole:undefined}],
    [['ELLIPSE',20,20],{shape:'ROUND',size_mil:[20,20],hole_diameter_mil:12,metallization:true},
      {hole:['ROUND',12],metallization:false}]
  ]){
    const f=fixture();
    Object.assign(f.board.components[0].pads[0],{pad_shape:shape},change);
    const operations=fullPlacementOperations(f,1);
    Object.assign(operations[0].expected_pad_positions[0].geometry,geometry);

    const result=await f.applyPlacement(operations);

    assert.equal(result.ok,false,JSON.stringify(result));
    assert.match(result.reason,/shape, size, hole, or plating/);
    assert.equal(f.calls.includes('begin'),false);
  }
});
test('atomic placement rolls back a changed raw Pad metallization flag before save',async()=>{
  const f=fixture(),operations=fullPlacementOperations(f,1),modify=f.api.pcb_PrimitiveComponent.modify;
  operations[0].expected_pad_positions[0].geometry.metallization=false;
  f.api.pcb_PrimitiveComponent.modify=async(...args)=>{
    const result=await modify(...args);
    f.board.components[0].pads[0].metallization=false;
    return result;
  };

  const result=await f.applyPlacement(operations);

  assert.match(result.reason,/metallization changed during placement/);
  assert.equal(result.rollback,'source_verified');
  assert.equal(f.calls.includes('save'),false);
});
test('atomic placement failure restores every component before save',async()=>{
  const f=fixture(),operations=fullPlacementOperations(f),baseline=f.source(),modify=f.api.pcb_PrimitiveComponent.modify;
  let modifications=0;
  f.api.pcb_PrimitiveComponent.modify=async(...args)=>{
    modifications++;
    if(modifications===12)throw new Error('simulated placement failure');
    return modify(...args);
  };
  const result=await f.applyPlacement(operations);
  assert.equal(result.ok,false);
  assert.equal(result.rollback,'source_verified',JSON.stringify(result));
  assert.equal(f.source(),baseline);
  assert.equal(f.calls.filter(call=>call==='begin').length,1);
  assert.equal(f.calls.filter(call=>call==='rollback').length,1);
  assert.equal(f.calls.includes('save'),false);
});
test('atomic placement preserves Device and Footprint library identities',async()=>{
  const f=fixture(),operations=fullPlacementOperations(f,1),modify=f.api.pcb_PrimitiveComponent.modify;
  f.api.pcb_PrimitiveComponent.modify=async(...args)=>{
    const result=await modify(...args);
    f.board.components[0].footprint.uuid='changed-footprint';
    return result;
  };
  const result=await f.applyPlacement(operations);
  assert.equal(result.ok,false);
  assert.match(result.reason,/Component readback mismatch/);
  assert.equal(result.rollback,'source_verified');
});
test('atomic placement save uncertainty is never reported as saved or rolled back',async()=>{
  const f=fixture(),operations=fullPlacementOperations(f,1);
  f.api.pcb_Document.save=async()=>{f.calls.push('save');return false;};
  const result=await f.applyPlacement(operations);
  assert.equal(result.ok,false);
  assert.equal(result.status,'save_unconfirmed');
  assert.equal(result.committed,true);
  assert.equal(result.saved_to_native_project,false);
  assert.equal(f.calls.includes('rollback'),false);
  assert.equal(f.board.components[0].x,200);
});
test('atomic placement profile refuses incomplete inventory and mixed operations before writes',async()=>{
  const f=fixture();
  const incomplete=await f.applyPlacement([]);
  assert.equal(incomplete.ok,false);
  assert(!f.calls.includes('begin'));
  const mixed=await f.applyPlacement([{kind:'move',component_id:'c1',x:200,y:300}]);
  assert.equal(mixed.ok,false);
  assert.match(mixed.reason,/only place_on_layer/);
  assert(!f.calls.includes('begin'));
});
test('component placement accepts native physical-pad precision rounded to a tenth mil',async()=>{
  const f=fixture(),modify=f.api.pcb_PrimitiveComponent.modify;
  f.api.pcb_PrimitiveComponent.modify=async(id,props)=>{
    const result=await modify(id,props),component=f.board.components.find(item=>item.id===id);
    for(const pad of component.pads){pad.x=Math.round(pad.x*10)/10;pad.y=Math.round(pad.y*10)/10;}
    return result;
  };
  const result=await f.apply([{kind:'move',component_id:'c1',x:200.03,y:300.04}]);
  assert.equal(result.ok,true,JSON.stringify(result));
  assert.equal(f.board.components[0].x,200.03);
  assert.equal(f.board.components[0].y,300.04);
  assert.equal(f.calls.at(-1),'commit');
});
test('closed outline readback accepts EDA-normalized reversed traversal',async()=>{
  const f=fixture(),create=f.api.pcb_PrimitivePolyline.create;
  f.api.pcb_PrimitivePolyline.create=async(...args)=>{
    const obj=await create(...args),source=args[2].getSource();
    const points=[[source[0],source[1]]];
    for(let index=3;index<source.length;index+=2)points.push([source[index],source[index+1]]);
    points.pop();
    const reversed=[points[0],...points.slice(1).reverse(),points[0]];
    f.board.outlines[0].polygon={getSource:()=>[reversed[0][0],reversed[0][1],'L',...reversed.slice(1).flat()]};
    return obj;
  };
  const r=await f.apply([outline]);
  assert.equal(r.ok,true,JSON.stringify(r));assert.equal(f.board.outlines.length,1);
  assert.equal(r.drc_required,true);
});
test('outline replacement changes geometry but preserves the exact primitive identity',async()=>{
  const f=fixture(),oldSource=[20,20,'L',80,20,80,80,20,80,20,20];
  f.board.outlines.push({id:'outline0',net:'',layer:11,width:2,polygon:oldSource});
  const r=await f.apply([replacementOutline]);
  assert.equal(r.ok,true,JSON.stringify(r));assert.equal(f.board.outlines.length,1);
  assert.deepEqual(f.board.outlines[0].polygon.getSource(),[0,0,'L',400,0,400,600,0,600,0,0]);
  assert.deepEqual(f.calls,['begin','outline-modify','commit']);
});
test('outline creation readback normalizes nested library UUID objects',async()=>{
  const f=fixture();
  const originalGetAll=f.api.pcb_PrimitiveComponent.getAll;
  const originalGet=f.api.pcb_PrimitiveComponent.get;
  const withFreshLibraryObjects=object=>({...object,
    getState_Component:()=>structuredClone(object.getState_Component()),
  });
  f.api.pcb_PrimitiveComponent.getAll=async()=>
    (await originalGetAll()).map(withFreshLibraryObjects);
  f.api.pcb_PrimitiveComponent.get=async id=>{
    const object=await originalGet(id);
    return object?withFreshLibraryObjects(object):object;
  };
  f.board.components[0].device={libraryUuid:'fixture-device-library',
    uuid:{uuid:'fixture-device',name:'Fixture Device'}};

  const result=await f.apply([outline]);

  assert.equal(result.ok,true,JSON.stringify(result));
  assert.equal(f.board.outlines.length,1);
  assert.deepEqual(f.board.outlines[0].polygon.getSource(),[0,0,'L',400,0,400,600,0,600,0,0]);
  assert.equal(result.created_ids.length,1);
  assert.deepEqual(f.calls,['begin','outline','commit']);
});
test('visual-only footprint batch resolves the exact library item and verifies physical pad numbers',async()=>{
  const f=fixture();f.board.components=[];
  const operation={kind:'footprint',library_uuid:'a'.repeat(32),footprint_uuid:'b'.repeat(16),designator:'U1',
    x:200,y:300,rotation:90,expected_pad_numbers:['1','2'],visual_only:true};
  const r=await f.apply([operation]);
  assert.equal(r.ok,true,JSON.stringify(r));assert.equal(r.visual_only_component_count,1);assert.equal(r.visual_only_no_device_or_net_binding,true);
  assert.equal(f.board.components[0].designator,'U1');assert.equal(f.board.components[0].device,undefined);
  assert.deepEqual(f.board.components[0].pads.map(pad=>pad.number),['1','2']);
  assert.ok(f.calls.indexOf('resolve-footprint') < f.calls.indexOf('begin'));
  assert.deepEqual(f.footprintLookups,[{uuid:'b'.repeat(16),libraryUuid:'a'.repeat(32)}]);
  assert.deepEqual(f.calls,['resolve-footprint','begin','footprint','move','commit']);
});
test('footprint lookup failure is diagnosed before opening a write group',async()=>{
  const f=fixture();f.board.components=[];
  f.api.lib_Footprint.get=async()=>{f.calls.push('resolve-footprint');throw {name:'Error',code:'LIBRARY_MISSING',message:{detail:'not found',token:'private'}};};
  const operation={kind:'footprint',library_uuid:'a'.repeat(32),footprint_uuid:'b'.repeat(16),designator:'U1',
    x:200,y:300,rotation:90,expected_pad_numbers:['1','2'],visual_only:true};
  const r=await f.apply([operation]);
  assert.equal(r.ok,false);assert.equal(r.stage,'resolve-footprint-U1');assert.equal(r.rollback,'not_needed');
  assert.match(r.reason,/LIBRARY_MISSING/);assert.match(r.reason,/detail/);assert.doesNotMatch(r.reason,/private/);
  assert.deepEqual(f.calls,['resolve-footprint']);
});
test('stale baseline prevents any geometry writes',async()=>{
  const f=fixture(),old=sha(f.source());f.board.components[0].x++;
  const r=await run('apply_drawing_batch',f.api,{operations:[move],plan_id:'a'.repeat(32),expected_source_sha256:old});
  assert.equal(r.ok,false);assert.deepEqual(f.calls,[]);
});
test('identity mismatch never touches the other document',async()=>{
  const f=fixture();f.focus.uuid='other';let read=false;
  f.api.sys_FileManager.getDocumentSource=async()=>{read=true;return f.source();};
  const r=await f.apply([move]);assert.equal(r.ok,false);assert.equal(read,false);assert.deepEqual(f.calls,[]);
});
for (const [label,change,ops] of [
  ['locked component',f=>f.board.components[0].locked=true,[move]],
  ['negative plane routing',f=>f.board.layers[1].type='PLANE',[line]],
  ['unused signal layer',f=>f.board.layers[1].layerStatus=0,[line]],
  ['unknown net',()=>{},[{...line,net:'UNDECLARED'}]],
  ['zero segment',()=>{},[{...line,x2:10,y2:20}]],
  ['nonfinite coordinate',()=>{},[{...move,x:NaN}]],
  ['duplicate moves',()=>{},[move,move]],
  ['outline over existing board outline',f=>{f.board.outlines.push({id:'old-outline',layer:11});},[outline]],
  ['outline self-intersection',()=>{},[{...outline,points:[[0,0],[400,600],[0,600],[400,0],[0,0]]}]],
  ['blind/unknown operation',()=>{},[{kind:'blind-via'}]],
])test(`preflight refuses ${label} before command group`,async()=>{
  const f=fixture();change(f);const r=await f.apply(ops);assert.equal(r.ok,false);assert.deepEqual(f.calls,[]);
});
test('mid-batch failure rolls back and verifies baseline source',async()=>{
  const f=fixture(),original=f.source();f.api.pcb_PrimitiveVia.create=async()=>{throw Error('fixture failure');};
  const r=await f.apply([move,via]);assert.equal(r.ok,false);assert.equal(r.rollback,'source_verified');assert.equal(f.source(),original);assert(!f.calls.includes('commit'));
});
test('physical net corruption in modify rejects and rolls back',async()=>{
  const f=fixture(),modify=f.api.pcb_PrimitiveComponent.modify;
  f.api.pcb_PrimitiveComponent.modify=async(...args)=>{const o=await modify(...args);f.board.components[0].pads[1].net='VCC';return o;};
  const r=await f.apply([move]);assert.equal(r.ok,false);assert.equal(r.rollback,'source_verified');
});
test('automatic line splitting cannot masquerade as exact readback',async()=>{
  const f=fixture(),create=f.api.pcb_PrimitiveLine.create;
  f.api.pcb_PrimitiveLine.create=async(...args)=>{const o=await create(...args);f.board.lines[0].x2--;return o;};
  const r=await f.apply([line]);assert.equal(r.ok,false);assert.equal(r.rollback,'source_verified');
});
test('focus drift after writing never rolls back the new focused board',async()=>{
  const f=fixture(),modify=f.api.pcb_PrimitiveComponent.modify;
  f.api.pcb_PrimitiveComponent.modify=async(...args)=>{const o=await modify(...args);f.focus.uuid='other';return o;};
  const r=await f.apply([move]);assert.equal(r.ok,false);assert.equal(r.recovery_required,true);assert.equal(r.rollback,'unverified');assert(!f.calls.includes('rollback'));
});
test('false rollback reports recovery required',async()=>{
  const f=fixture();f.api.pcb_PrimitiveVia.create=async()=>undefined;f.api.pcb_Document.rollbackCommandGroup=async()=>false;
  const r=await f.apply([move,via]);assert.equal(r.ok,false);assert.equal(r.recovery_required,true);
});
test('commit failure does not return completed',async()=>{
  const f=fixture();f.api.pcb_Document.commitCommandGroup=async()=>false;
  const r=await f.apply([move]);assert.equal(r.ok,false);assert.equal(r.rollback,'source_verified');
});
test('native export hashes bytes and saves only the bound unchanged document',async()=>{
  const f=fixture();let saved=0;
  f.api.sys_FileManager.getProjectFile=async()=>new File(['fixture archive'],'native.epro2');
  f.api.sys_FileSystem={saveFileToFileSystem:async(p,file)=>{saved++;assert.equal(p,'managed-output.epro2');assert.equal(await file.text(),'fixture archive');return true;}};
  const r=await run('export_drawing_copy',f.api,{expected_source_sha256:sha(f.source()),artifact_path:'managed-output.epro2'});
  assert.equal(r.ok,true);assert.equal(r.archive_sha256,sha('fixture archive'));assert.equal(saved,1);assert.equal(r.native_reopen_verified,false);
});
test('export aborts if source changes while native archive is generated',async()=>{
  const f=fixture();let saved=0;
  f.api.sys_FileManager.getProjectFile=async()=>{f.board.components[0].x++;return new File(['fixture'],'native.epro2');};
  f.api.sys_FileSystem={saveFileToFileSystem:async()=>{saved++;return true;}};
  const r=await run('export_drawing_copy',f.api,{expected_source_sha256:sha(f.source()),artifact_path:'managed-output.epro2'});
  assert.equal(r.ok,false);assert.equal(saved,0);
});
test('manufacturing export writes exact Gerber, BOM and metric pick-and-place files',async()=>{
  const f=fixture(),saved=new Map(),baseline=await run('drawing_state',f.api),sourceHash=baseline.semantic_source_sha256;
  addCopperPourReadback(f);
  const originalSource=f.source;
  f.api.pcb_ManufactureData={
    getGerberFile:async name=>{f.calls.push(['gerber',name]);const ordered=JSON.stringify(f.board);
      const reordered=JSON.stringify(Object.fromEntries(Object.entries(f.board).reverse()));
      f.source=()=>originalSource().replace(ordered,reordered);return new File(['gerber'],name+'.zip');},
    getBomFile:async(name,type)=>{f.calls.push(['bom',name,type]);return new File(['bom'],name+'.xlsx');},
    getPickAndPlaceFile:async(name,type,unit)=>{f.calls.push(['pnp',name,type,unit]);return new File(['pnp'],name+'.txt');}
  };
  f.api.sys_FileSystem={saveFileToFileSystem:async(path,file)=>{saved.set(path,new Uint8Array(await file.arrayBuffer()));return true;}};
  const directory=`C:\\pcb\\pcb-${'a'.repeat(32)}-${sourceHash.slice(0,16)}-${'b'.repeat(16)}`;
  const r=await run('export_manufacturing',f.api,{expected_source_sha256:sourceHash,artifact_directory:directory});
  assert.equal(r.ok,true,JSON.stringify(r));assert.equal(r.manufacturing_acceptance,false);assert.equal(r.files.length,3);
  assert.deepEqual([...saved.keys()],['C:\\pcb\\pcb-'+ 'a'.repeat(32)+'-'+sourceHash.slice(0,16)+'-'+'b'.repeat(16)+'\\Gerber.zip',
    'C:\\pcb\\pcb-'+'a'.repeat(32)+'-'+sourceHash.slice(0,16)+'-'+'b'.repeat(16)+'\\BOM.xlsx',
    'C:\\pcb\\pcb-'+'a'.repeat(32)+'-'+sourceHash.slice(0,16)+'-'+'b'.repeat(16)+'\\PickAndPlace.tsv']);
  assert.deepEqual(f.calls.map(call=>call[0]),['gerber','bom','pnp']);
  assert.deepEqual(f.calls[2].slice(2),['csv','mm']);
});
test('manufacturing export accepts derived POURED serialization refresh with stable design and fill readback',async()=>{
  const f=fixture(),saved=new Map(),base=f.source();
  addCopperPourReadback(f);
  const record=(type,ticket,body)=>JSON.stringify({type,ticket,id:`${ticket}`.padStart(16,'0')})+'||'+JSON.stringify(body)+'|';
  const outline=record('POUR',2,{primitiveId:'pour-1',layer:1,net:'GND',points:[[0,0],[100,0],[100,100],[0,0]]});
  const cache=value=>record('POURED',3,{pourPrimitiveId:'pour-1',fill:value});
  f.source=()=>`${base}\n${outline}\n${cache('old-fill-cache')}`;
  const before=await run('drawing_state',f.api);
  const originalSource=f.source;
  f.api.pcb_ManufactureData={
    getGerberFile:async name=>{f.source=()=>`${base}\n${outline}\n${cache('refreshed-fill-cache')}`;return new File(['gerber'],name+'.zip');},
    getBomFile:async name=>new File(['bom'],name+'.xlsx'),
    getPickAndPlaceFile:async name=>new File(['pnp'],name+'.txt')
  };
  f.api.sys_FileSystem={saveFileToFileSystem:async(path,file)=>{saved.set(path,new Uint8Array(await file.arrayBuffer()));return true;}};
  const directory=`C:\\pcb\\pcb-${'a'.repeat(32)}-${before.semantic_source_sha256.slice(0,16)}-${'b'.repeat(16)}`;

  const result=await run('export_manufacturing',f.api,{expected_source_sha256:before.semantic_source_sha256,
    artifact_directory:directory});

  assert.equal(result.ok,true,JSON.stringify(result));
  assert.equal(result.source_sha256_before,before.semantic_source_sha256);
  assert.notEqual(result.source_sha256_after,before.semantic_source_sha256);
  assert.equal(result.non_pour_source_sha256_before,before.non_pour_semantic_source_sha256);
  assert.equal(result.non_pour_source_sha256_after,before.non_pour_semantic_source_sha256);
  assert.equal(result.design_records_stable,true);
  assert.deepEqual(result.copper_fill_snapshot_after,result.copper_fill_snapshot_before);
  assert.equal(saved.size,3);
  f.source=originalSource;
});
test('manufacturing export refuses an incomplete native copper-fill readback',async()=>{
  const f=fixture(),saved=[];
  const pour=addCopperPourReadback(f);
  f.api.pcb_ManufactureData={
    getGerberFile:async name=>{pour.fills=[{fill:false}];return new File(['gerber'],name+'.zip');},
    getBomFile:async name=>new File(['bom'],name+'.xlsx'),
    getPickAndPlaceFile:async name=>new File(['pnp'],name+'.tsv')
  };
  f.api.sys_FileSystem={saveFileToFileSystem:async path=>{saved.push(path);return true;}};
  const baseline=await run('drawing_state',f.api);
  const directory=`C:\\pcb\\pcb-${'a'.repeat(32)}-${baseline.semantic_source_sha256.slice(0,16)}-${'b'.repeat(16)}`;

  const result=await run('export_manufacturing',f.api,{expected_source_sha256:baseline.semantic_source_sha256,
    artifact_directory:directory});

  assert.equal(result.ok,false);
  assert.equal(result.status,'rejected');
  assert.match(result.reason,/unfilled/);
  assert.equal(saved.length,0);
});
test('manufacturing export stops after a mid-export source change',async()=>{
  const f=fixture(),saved=[];let bomCalls=0;const baseline=await run('drawing_state',f.api),sourceHash=baseline.semantic_source_sha256;
  addCopperPourReadback(f);
  f.api.pcb_ManufactureData={
    getGerberFile:async name=>new File(['gerber'],name+'.zip'),
    getBomFile:async name=>{bomCalls++;f.board.components[0].x++;return new File(['bom'],name+'.xlsx');},
    getPickAndPlaceFile:async name=>new File(['pnp'],name+'.txt')
  };
  f.api.sys_FileSystem={saveFileToFileSystem:async path=>{saved.push(path);return true;}};
  const directory=`C:\\pcb\\pcb-${'a'.repeat(32)}-${sourceHash.slice(0,16)}-${'b'.repeat(16)}`;
  const r=await run('export_manufacturing',f.api,{expected_source_sha256:sourceHash,artifact_directory:directory});
  assert.equal(r.ok,false);assert.equal(r.status,'partial');assert.equal(bomCalls,1);assert.equal(saved.length,1);
  assert.equal(r.files[0].name,'Gerber.zip');
});
test('four-layer promotion verifies inner SIGNAL layers and preserves native design inventories',async()=>{
  const f=fixture();
  f.board.layers[1].id=2;
  f.api.dmt_Project={getCurrentProjectInfo:async()=>({uuid:'project'})};
  f.api.dmt_Board={getAllBoardsInfo:async()=>[{name:'test',parentProjectUuid:'project',
    pcb:{uuid:'pcb'},schematic:{uuid:'sch'}}]};
  f.board.layers.push(
    {id:15,type:'SIGNAL',layerStatus:0,locked:false},
    {id:16,type:'SIGNAL',layerStatus:0,locked:false});
  const baseline=await run('drawing_state',f.api);
  let copperLayerCount=2;
  f.api.pcb_Layer.getTheNumberOfCopperLayers=async()=>copperLayerCount;
  f.api.pcb_Layer.setTheNumberOfCopperLayers=async count=>{
    if(count!==4)return false;
    copperLayerCount=4;
    for(const layer of f.board.layers)if(layer.id===15||layer.id===16)layer.layerStatus=1;
    return true;
  };
  const result=await run('set_test_board_copper_layers',f.api,{expected_source_sha256:baseline.semantic_source_sha256,
    attempt_id:'b'.repeat(32)});
  assert.equal(result.ok,true,JSON.stringify(result));assert.equal(result.copper_layer_count,4);
  assert.deepEqual(result.enabled_signal_layers,[1,2,15,16]);
  assert.equal(result.inventories_stable,true);assert.equal(f.board.lines.length,0);assert.equal(f.board.vias.length,0);
  assert(f.calls.includes('begin'));assert(f.calls.includes('commit'));assert(!f.calls.includes('rollback'));
});
test('four-layer promotion rolls back and verifies restoration if inner-layer readback fails',async()=>{
  const f=fixture(),original=structuredClone(f.board);
  f.board.layers[1].id=2;
  f.api.dmt_Project={getCurrentProjectInfo:async()=>({uuid:'project'})};
  f.api.dmt_Board={getAllBoardsInfo:async()=>[{name:'test',parentProjectUuid:'project',
    pcb:{uuid:'pcb'},schematic:{uuid:'sch'}}]};
  f.board.layers.push({id:15,type:'SIGNAL',layerStatus:0,locked:false},{id:16,type:'SIGNAL',layerStatus:0,locked:false});
  const baseline=await run('drawing_state',f.api);
  let copperLayerCount=2;
  f.api.pcb_Layer.getTheNumberOfCopperLayers=async()=>copperLayerCount;
  f.api.pcb_Layer.setTheNumberOfCopperLayers=async count=>{copperLayerCount=count;return true;};
  const rollback=f.api.pcb_Document.rollbackCommandGroup;
  f.api.pcb_Document.rollbackCommandGroup=async id=>{copperLayerCount=2;return rollback(id);};
  const result=await run('set_test_board_copper_layers',f.api,{expected_source_sha256:baseline.semantic_source_sha256,
    attempt_id:'c'.repeat(32)});
  assert.equal(result.ok,false);assert.equal(result.status,'rejected');assert.equal(result.rollback_verified,true);
  assert.equal(copperLayerCount,2);assert(f.calls.includes('rollback'));assert(!f.calls.includes('commit'));
  assert.equal(f.board.components.length,original.components.length);assert.equal(f.board.lines.length,original.lines.length);
});
test('native auto-layout accepts a zero total-count field only when all target components verify successful',async()=>{
  const f=fixture(),baseline=await run('drawing_state',f.api);
  f.api.dmt_Project={getCurrentProjectInfo:async()=>({uuid:'project'})};
  f.api.dmt_Board={getAllBoardsInfo:async()=>[{name:'test Board',parentProjectUuid:'project',
    pcb:{uuid:'pcb'},schematic:{uuid:'sch'}}]};
  f.api.pcb_Document.autoLayout=async()=>({success:true,totalComponentsCount:0,successComponentsCount:1,
    failedComponents:[],duration:12});
  const attempt='d'.repeat(32);
  const result=await run('auto_layout_board',f.api,{expected_source_sha256:baseline.semantic_source_sha256,attempt_id:attempt});
  assert.equal(result.ok,true,JSON.stringify(result));assert.equal(result.status,'completed');
  assert.equal(result.total_components,1);assert.equal(result.reported_total_components,0);
  assert.equal(result.success_components,1);
  assert.equal(result.total_component_count_reported_as_zero,true);
  assert.equal(result.electrical_inventory_stable,true);assert.equal(result.track_count,null);
});
test('native router is explicit, preserves tracks and selects only enabled signal layers',async()=>{
  const f=fixture(),r=await run('start_auto_route',f.api,{routing_nets:['GND','VCC'],layers:[1,15],expected_source_sha256:sha(f.source())});
  assert.equal(r.ok,true,JSON.stringify(r));assert.equal(r.status,'started');assert.deepEqual(f.routeProps,{RoutingNets:['GND','VCC'],layers:[1,15],ignoreNets:[],cornerStyle:0,existingPrimitiveMode:'keep',optimization:1});
});
test('router rejects PLANE layers, unknown nets and stale source before starting',async()=>{
  const f=fixture();f.board.layers[1].type='PLANE';
  const plane=await run('start_auto_route',f.api,{routing_nets:['GND'],layers:[15],expected_source_sha256:sha(f.source())});
  assert.equal(plane.ok,false);assert(!f.calls.includes('route-start'));
  f.board.layers[1].type='SIGNAL';
  const unknown=await run('start_auto_route',f.api,{routing_nets:['unknown'],layers:[15],expected_source_sha256:sha(f.source())});
  assert.equal(unknown.ok,false);assert(!f.calls.includes('route-start'));
  const stale=await run('start_auto_route',f.api,{routing_nets:['GND'],layers:[15],expected_source_sha256:'0'.repeat(64)});
  assert.equal(stale.ok,false);assert(!f.calls.includes('route-start'));
});
test('router status reports terminal source digest and paginates all ratlines',async()=>{
  const f=fixture();f.jobStatus={jobId:'job-1',state:'completed',progress:100,partial:false};
  f.ratlines=Array.from({length:205},(_,i)=>({id:String(i)}));
  const r=await run('auto_route_status',f.api,{job_id:'job-1',expected_source_sha256:sha(f.source())});
  assert.equal(r.ok,true);assert.equal(r.unrouted_ratlines.total,205);assert.equal(r.unrouted_ratlines.pages,2);
  assert.equal(r.source_changed,false);assert.equal(r.requires_drc,true);
  assert.deepEqual(r.recent_logs,[]);
});
test('router status never calls ratline API while the engine is active',async()=>{
  const f=fixture();let pages=0;f.api.pcb_Document.getRatlines=async()=>{pages++;return {items:[],hasMore:false};};
  const r=await run('auto_route_status',f.api,{job_id:'job-1',expected_source_sha256:sha(f.source())});
  assert.equal(r.state,'running');assert.equal(r.unrouted_ratlines,null);assert.equal(pages,0);
});
test('router cancellation only requests cancellation of an active target job',async()=>{
  const f=fixture(),r=await run('cancel_auto_route',f.api,{job_id:'job-1'});
  assert.equal(r.cancel_requested,true);assert.match(r.limitation,/not a terminal state/);
  f.jobStatus.state='completed';const denied=await run('cancel_auto_route',f.api,{job_id:'job-1'});assert.equal(denied.ok,false);
});
