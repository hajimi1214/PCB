// Fixed validation helpers used only by the reviewed schematic-import actions.
const __SCHEMATIC_IMPORT_VALIDATION__ = (() => {
  const fail = (status, reason, extra = {}) => ({ok:false,status,reason,...extra});
  const read = (object, name) => {
    if (typeof object?.[name] !== "function") throw new Error(`UNSUPPORTED_GETTER:${name}`);
    return object[name]();
  };
  const stableSchematicSource = (source,pageUuid) => {
    if(typeof source!=="string"||new TextEncoder().encode(source).length>8*1024*1024)
      throw new Error("Schematic source is absent or exceeds 8 MiB");
    const newline=source.indexOf("\n"),lineEnd=newline<0?source.length:newline;
    const head=source.slice(0,lineEnd).replace(/\r$/,"");
    const split=head.indexOf("||");
    if(split<0)throw new Error("Schematic source DOCHEAD delimiter is missing");
    let shell,body;
    try{shell=JSON.parse(head.slice(0,split));body=JSON.parse(head.slice(split+2).replace(/\|$/,""));}
    catch(_){throw new Error("Schematic source DOCHEAD is malformed");}
    if(shell?.type!=="DOCHEAD"||body?.uuid!==pageUuid)throw new Error("Schematic source page identity differs");
    delete body.client;delete body.updateTime;delete body.version;
    const tail=newline<0?"":source.slice(newline);
    return JSON.stringify(shell)+"||"+JSON.stringify(body)+"|"+tail;
  };
  const connectivitySignature = async netlist => {
    if(!netlist||typeof netlist.projectId!=="string"||!netlist.components||typeof netlist.components!=="object")
      throw new Error("Native schematic netlist is malformed");
    const compareText=(left,right)=>left<right?-1:left>right?1:0;
    const components=[];
    for(const [key,component] of Object.entries(netlist.components)){
      const props=component?.props,pinMap=component?.pinInfoMap;
      if(!props||typeof props!=="object"||!pinMap||typeof pinMap!=="object")throw new Error("Native schematic component or pin map is malformed");
      const pins=Object.entries(pinMap).map(([pinKey,pin])=>{
        if(!pin||typeof pin!=="object")throw new Error("Native schematic pin record is malformed");
        const number=typeof pin.number==="string"&&pin.number?pin.number:String(pinKey);
        return [number,typeof pin.name==="string"?pin.name:null,typeof pin.net==="string"&&pin.net?pin.net:null,
          typeof pin.pinClass==="string"?pin.pinClass:null,
          typeof pin.pinDifferentialPairClass==="string"?pin.pinDifferentialPairClass:null];
      });
      pins.sort((left,right)=>compareText(JSON.stringify(left),JSON.stringify(right)));
      components.push([key,props.Designator,props["Unique ID"],props.Device,props.Footprint,props["Convert to PCB"],pins]);
    }
    components.sort((left,right)=>compareText(JSON.stringify(left),JSON.stringify(right)));
    const serialized=JSON.stringify({project_uuid:netlist.projectId,components});
    return {sha256:await sha256(serialized),component_count:components.length,
      pin_count:components.reduce((count,component)=>count+component[6].length,0)};
  };
  const sha256 = async value => {
    const digest=await globalThis.crypto.subtle.digest("SHA-256",new TextEncoder().encode(value));
    return Array.from(new Uint8Array(digest),byte=>byte.toString(16).padStart(2,"0")).join("");
  };
  const libraryUuid = value => {
    if (typeof value === "string" && value) return value;
    if (value && typeof value === "object" && typeof value.uuid === "string" && value.uuid) return value.uuid;
    return null;
  };
  const identity = component => {
    const reference = read(component,"getState_Designator");
    const uniqueId = read(component,"getState_UniqueId");
    const device = read(component,"getState_Component");
    const footprint = read(component,"getState_Footprint");
    return {
      primitive_id:read(component,"getState_PrimitiveId"),designator:reference??null,unique_id:uniqueId??null,
      device_uuid:libraryUuid(device?.uuid),footprint_uuid:libraryUuid(footprint?.uuid),
      device_library_uuid:device?.libraryUuid??null,footprint_library_uuid:footprint?.libraryUuid??null,
    };
  };
  const readNativeSchematicNetlist = async (api, projectUuid, pcbUuid, schematicUuid) => {
    const boards = await api.dmt_Board.getAllBoardsInfo();
    const matches = Array.isArray(boards) ? boards.filter(board=>board?.parentProjectUuid===projectUuid&&
      board?.pcb?.uuid===pcbUuid&&board?.schematic?.uuid===schematicUuid) : [];
    if (matches.length!==1 || !Array.isArray(matches[0].schematic?.page) || !matches[0].schematic.page.length)
      return fail("target_mismatch","Copied schematic is not uniquely associated with the exact target Board");
    if (typeof api.sch_ManufactureData?.getNetlistFile!=="function")
      return fail("unsupported","sch_ManufactureData.getNetlistFile is absent");
    const firstPage=matches[0].schematic.page[0];
    const tab=await api.dmt_EditorControl.openDocument(firstPage.uuid);
    if (typeof tab!=="string"||!tab||await api.dmt_EditorControl.activateDocument(tab)!==true||
        await api.dmt_EditorControl.waitForDocumentReady(tab,30000)!==true)
      return fail("unavailable","The copied schematic page could not be activated for native netlist capture");
    const pageFocus=await api.dmt_SelectControl.getCurrentDocumentInfo();
    if (pageFocus?.uuid!==firstPage.uuid||pageFocus?.parentProjectUuid!==projectUuid||pageFocus?.documentType!==1)
      return fail("target_mismatch","Schematic netlist capture did not focus the exact copied page");
    const file=await api.sch_ManufactureData.getNetlistFile(undefined,"JLCEDA");
    if (!file||typeof file.arrayBuffer!=="function"||!Number.isFinite(file.size)||file.size<=0||file.size>80*1024*1024)
      return fail("unsupported","Native schematic netlist is absent or exceeds the supported limit");
    const bytes=await file.arrayBuffer();
    if (!(bytes instanceof ArrayBuffer)||bytes.byteLength!==file.size)
      return fail("unsupported","Native schematic netlist size differs from its byte buffer");
    let netlist;
    try{netlist=JSON.parse(new TextDecoder().decode(bytes));}
    catch(_){return fail("unsupported","Native schematic netlist is not valid JSON");}
    if (netlist?.projectId!==projectUuid||!netlist.components||typeof netlist.components!=="object")
      return fail("target_mismatch","Native schematic netlist project identity differs from the working copy");
    const digest=await globalThis.crypto.subtle.digest("SHA-256",bytes);
    const sha256=Array.from(new Uint8Array(digest),byte=>byte.toString(16).padStart(2,"0")).join("");
    return {ok:true,netlist,netlist_sha256:sha256,netlist_bytes:file.size,
      board_name:matches[0].name,pages:matches[0].schematic.page.map(page=>({uuid:page.uuid,name:page.name}))};
  };
  const expectedInventory = netlist => {
    const rows=[];
    const excluded=[];
    const malformed=[];
    for (const [key,component] of Object.entries(netlist.components)) {
      const props=component?.props;
      if (!props||typeof props!=="object") {malformed.push({key,reason:"missing component properties"});continue;}
      const convert=String(props["Convert to PCB"]??"").trim().toLowerCase();
      if (convert==="no"||convert==="false"||convert==="0") {excluded.push(props.Designator??key);continue;}
      const reference=props.Designator,uniqueId=props["Unique ID"],deviceUuid=props.Device,footprintUuid=props.Footprint;
      if (convert!=="yes"&&convert!=="true"&&convert!=="1")
        malformed.push({designator:reference??key,reason:"Convert to PCB property is not explicit"});
      if (![reference,uniqueId,deviceUuid,footprintUuid].every(value=>typeof value==="string"&&value) ||
          !component.pinInfoMap||typeof component.pinInfoMap!=="object") {
        malformed.push({designator:reference??key,reason:"exact designator, unique ID, Device, Footprint, or pin map is missing"});
        continue;
      }
      const pins=[];
      for (const [pinKey,pin] of Object.entries(component.pinInfoMap)) {
        const number=typeof pin?.number==="string"&&pin.number?pin.number:String(pinKey);
        const net=typeof pin?.net==="string"&&pin.net?pin.net:null;
        if(!number)malformed.push({designator:reference,reason:"schematic pin number is missing"});
        pins.push({number,net});
      }
      rows.push({designator:reference,unique_id:uniqueId,device_uuid:deviceUuid,footprint_uuid:footprintUuid,pins});
    }
    const counts=new Map();
    for(const row of rows)counts.set(row.designator,(counts.get(row.designator)||0)+1);
    const duplicateDesignators=[...counts].filter(([,count])=>count>1).map(([designator,count])=>({designator,count}));
    const pinNets=new Map();
    for(const row of rows)for(const pin of row.pins){
      const key=JSON.stringify([row.unique_id,row.designator,pin.number]);
      if(!pinNets.has(key))pinNets.set(key,{unique_id:row.unique_id,designator:row.designator,pin_number:pin.number,nets:new Set()});
      pinNets.get(key).nets.add(pin.net);
    }
    const conflicts=[...pinNets.values()].filter(item=>item.nets.size!==1).map(item=>({
      unique_id:item.unique_id,designator:item.designator,pin_number:item.pin_number,
      nets:[...item.nets].map(net=>net??"").sort()}));
    return {components:rows,excluded_components:excluded,malformed,duplicate_designators:duplicateDesignators,conflicting_pin_nets:conflicts,
      expected_component_count:rows.length,expected_pin_count:rows.reduce((sum,row)=>sum+row.pins.length,0),
      expected_physical_pad_net_map:pinNets};
  };
  const stablePcbSourceSignature = source => {
    if(typeof source!=="string"||new TextEncoder().encode(source).length>8*1024*1024)
      throw new Error("PCB source is absent or exceeds 8 MiB");
    const newline=source.indexOf("\n"),lineEnd=newline<0?source.length:newline;
    const head=source.slice(0,lineEnd).replace(/\r$/,"");
    const split=head.indexOf("||");
    if(split<0)throw new Error("PCB source DOCHEAD delimiter is missing");
    let shell,body;
    try{shell=JSON.parse(head.slice(0,split));body=JSON.parse(head.slice(split+2).replace(/\|$/,""));}
    catch(_){throw new Error("PCB source DOCHEAD is malformed");}
    if(shell?.type!=="DOCHEAD"||!body?.uuid)throw new Error("PCB source DOCHEAD identity is missing");
    delete body.updateTime;delete body.client;delete body.version;
    const tail=newline<0?"":source.slice(newline);
    return JSON.stringify(shell)+"||"+JSON.stringify(body)+"|"+tail;
  };
  const readPhysicalComponents = async api => {
    if(typeof api.pcb_PrimitivePad?.getAll!=="function")
      return {ok:false,reason:"Standalone PCB physical-pad reader is unavailable"};
    const components=await api.pcb_PrimitiveComponent.getAll();
    if(!Array.isArray(components)||components.length>1000)return {ok:false,reason:"PCB component inventory is invalid or exceeds the limit"};
    const rows=[],pads=[];
    for(const component of components){
      const row=identity(component);
      if(!row.designator||!row.unique_id||!row.device_uuid||!row.footprint_uuid)
        return {ok:false,reason:"Live PCB component lacks Designator, Unique ID, Device, or Footprint identity",component:row};
      if(typeof component.getAllPins!=="function")return {ok:false,reason:"Live physical-pad reader is unavailable",component:row};
      const physical=await component.getAllPins();
      if(!Array.isArray(physical)||pads.length+physical.length>100000)
        return {ok:false,reason:"Live physical-pad inventory is invalid or exceeds the limit",component:row};
      rows.push(row);
      for(const pad of physical)pads.push({component_id:row.primitive_id,designator:row.designator,unique_id:row.unique_id,
        primitive_id:read(pad,"getState_PrimitiveId"),parent_component_id:read(pad,"getState_ParentComponentPrimitiveId"),
        pad_number:read(pad,"getState_PadNumber"),net:read(pad,"getState_Net")||null,
        pad_type:read(pad,"getState_PadType"),pad_shape:read(pad,"getState_Pad")??null,
        hole:read(pad,"getState_Hole"),metallization:read(pad,"getState_Metallization"),
        special_pad:read(pad,"getState_SpecialPad")??null});
    }
    const componentIds=new Set(rows.map(row=>row.primitive_id));
    const physicalIds=new Set(pads.map(pad=>pad.primitive_id));
    const standalone=await api.pcb_PrimitivePad.getAll();
    if(!Array.isArray(standalone)||standalone.length>100000)
      return {ok:false,reason:"Standalone PCB physical-pad inventory is invalid or exceeds the limit"};
    for(const pad of standalone){
      const primitiveId=read(pad,"getState_PrimitiveId");
      if(physicalIds.has(primitiveId))continue;
      const parent=typeof pad?.getState_ParentComponentPrimitiveId==="function"?
        read(pad,"getState_ParentComponentPrimitiveId")??null:null;
      if(parent&&componentIds.has(parent))continue;
      if(parent)return {ok:false,reason:"Standalone pad points to an unobserved parent component",primitive_id:primitiveId,parent_component_id:parent};
      pads.push({component_id:null,parent_component_id:null,designator:null,unique_id:null,primitive_id:primitiveId,
        pad_number:read(pad,"getState_PadNumber"),net:read(pad,"getState_Net")||null,
        pad_type:read(pad,"getState_PadType"),pad_shape:read(pad,"getState_Pad")??null,
        hole:read(pad,"getState_Hole"),metallization:read(pad,"getState_Metallization"),
        special_pad:read(pad,"getState_SpecialPad")??null});
    }
    return {ok:true,components:rows,pads};
  };
  const readNativePcbNetlist = async (api, projectUuid) => {
    if(typeof api.pcb_ManufactureData?.getNetlistFile!=="function")
      return fail("unsupported","pcb_ManufactureData.getNetlistFile is absent");
    const file=await api.pcb_ManufactureData.getNetlistFile(undefined,"JLCEDA");
    if(!file||typeof file.arrayBuffer!=="function"||!Number.isFinite(file.size)||file.size<=0||file.size>80*1024*1024)
      return fail("unsupported","Native PCB netlist is absent or exceeds the supported limit");
    const bytes=await file.arrayBuffer();
    if(!(bytes instanceof ArrayBuffer)||bytes.byteLength!==file.size)
      return fail("unsupported","Native PCB netlist size differs from its byte buffer");
    let netlist;
    try{netlist=JSON.parse(new TextDecoder().decode(bytes));}
    catch(_){return fail("unsupported","Native PCB netlist is not valid JSON");}
    if(netlist?.projectId!==projectUuid||!netlist.components||typeof netlist.components!=="object")
      return fail("target_mismatch","Native PCB netlist project identity differs from the working copy");
    const digest=await globalThis.crypto.subtle.digest("SHA-256",bytes);
    return {ok:true,netlist,netlist_sha256:Array.from(new Uint8Array(digest),byte=>byte.toString(16).padStart(2,"0")).join(""),
      netlist_bytes:file.size};
  };
  const compareNativePcbNetlist = (sourceExpected, pcbNetlist, actual) => {
    const compareText=(left,right)=>left<right?-1:left>right?1:0;
    const result={missing_components:[],extra_components:[],pad_net_mismatches:[],collapsed_duplicate_pad_instances:[],
      wrong_device_footprint:[],diagnostics:[]};
    const expectedPadMap=sourceExpected?.expected_physical_pad_net_map;
    if(!(expectedPadMap instanceof Map)){
      result.diagnostics.push("Source expected physical-pad map is absent or invalid");
      return result;
    }
    const sourceComponents=new Map(sourceExpected.components.map(row=>[
      JSON.stringify([row.unique_id,row.designator]),row]));
    const pcbByIdentity=new Map();
    for(const component of Object.values(pcbNetlist.components)){
      const props=component?.props||{};
      const key=JSON.stringify([props["Unique ID"]||null,props.Designator||null]);
      if(pcbByIdentity.has(key))result.diagnostics.push("Duplicate native PCB component identity");
      pcbByIdentity.set(key,component);
    }
    for(const [key,source] of sourceComponents){
      const pcb=pcbByIdentity.get(key);
      if(!pcb){result.missing_components.push({designator:source.designator,unique_id:source.unique_id});continue;}
      const props=pcb.props||{};
      if(props.Device!==source.device_uuid||props.Footprint!==source.footprint_uuid)
        result.wrong_device_footprint.push({designator:source.designator,unique_id:source.unique_id,
          schematic_device_uuid:source.device_uuid,pcb_device_uuid:props.Device??null,
          schematic_footprint_uuid:source.footprint_uuid,pcb_footprint_uuid:props.Footprint??null});
    }
    for(const key of pcbByIdentity.keys())if(!sourceComponents.has(key)){
      let identity;try{identity=JSON.parse(key);}catch(_){identity=[null,null];}
      result.extra_components.push({unique_id:identity[0],designator:identity[1]});
    }
    const nativePads=new Map(),physicalPads=new Map(),mechanicalPads=new Map();
    for(const [identity,component] of pcbByIdentity){
      let item;try{item=JSON.parse(identity);}catch(_){continue;}
      const uniqueId=item[0],reference=item[1],pinMap=component?.pinInfoMap;
      if(!pinMap||typeof pinMap!=="object"){result.diagnostics.push(`Native PCB pin map is absent: ${reference}`);continue;}
      for(const [pinKey,pin] of Object.entries(pinMap)){
        const number=typeof pin?.number==="string"&&pin.number?pin.number:String(pinKey);
        const key=JSON.stringify([uniqueId,reference,number]);
        if(!nativePads.has(key))nativePads.set(key,[]);
        nativePads.get(key).push(typeof pin?.net==="string"&&pin.net?pin.net:null);
      }
    }
    const componentById=new Map(actual.components.map(component=>[component.primitive_id,component]));
    for(const pad of actual.pads){
      if(!pad.component_id){
        const mechanical=!!pad.hole&&!pad.metallization&&!pad.net;
        const special=!!pad.special_pad&&!pad.net;
        const markedSpecial=[1,2,"TEST","MARK_POINT"].includes(pad.pad_type)&&knownNets.has(pad.net);
        if(mechanical||special||markedSpecial)continue;
        result.diagnostics.push(`Unbound non-mechanical physical pad: ${pad.primitive_id}`);
        continue;
      }
      const parent=componentById.get(pad.component_id);
      if(!parent){result.diagnostics.push(`Physical pad has no live parent: ${pad.primitive_id}`);continue;}
      const key=JSON.stringify([parent.unique_id,parent.designator,pad.pad_number]);
      const exactMechanicalPad=pad.pad_number===""&&!!pad.hole&&pad.metallization===false&&!pad.net;
      if(exactMechanicalPad){
        if(!mechanicalPads.has(key))mechanicalPads.set(key,[]);
        mechanicalPads.get(key).push(pad);
      }
      const explainedMechanical=exactMechanicalPad&&!expectedPadMap.has(key);
      const explainedSpecial=!!pad.special_pad&&!pad.net&&!expectedPadMap.has(key);
      if(explainedMechanical||explainedSpecial)continue;
      if(!physicalPads.has(key))physicalPads.set(key,[]);
      physicalPads.get(key).push({net:pad.net||null,primitive_id:pad.primitive_id});
    }
    for(const key of new Set([...nativePads.keys(),...physicalPads.keys()])){
      const native=nativePads.get(key)||[],physicalRows=physicalPads.get(key)||[];
      const physical=physicalRows.map(row=>row.net);
      const nativeNets=[...new Set(native)].sort((left,right)=>compareText(String(left),String(right)));
      const physicalNets=[...new Set(physical)].sort((left,right)=>compareText(String(left),String(right)));
      let parsedKey;
      try{parsedKey=JSON.parse(key);}catch(_){parsedKey=null;}
      const isUnnumberedNativePad=Array.isArray(parsedKey)&&parsedKey.length===3&&parsedKey[2]==="";
      const sourceHasLogicalPad=expectedPadMap.has(key);
      if(isUnnumberedNativePad&&native.length){
        const holes=mechanicalPads.get(key)||[];
        if(sourceHasLogicalPad){
          if(holes.length)result.diagnostics.push(`Mechanical NPTH pad conflicts with a source logical pin: ${key}`);
          else if(!physical.length||nativeNets.length!==physicalNets.length||
              nativeNets.some((net,index)=>net!==physicalNets[index]))
            result.pad_net_mismatches.push({key,native_pad_count:native.length,physical_pad_count:physical.length,
              native_nets:native.slice().sort(),physical_nets:physical,
              physical_pad_ids:physicalRows.map(row=>row.primitive_id)});
          continue;
        }
        if(native.length===1&&native[0]===null&&holes.length===1){
          continue;
        }
        result.pad_net_mismatches.push({key,native_pad_count:native.length,physical_pad_count:physical.length,
          native_nets:native.slice().sort(),physical_nets:physical,
          physical_pad_ids:physicalRows.map(row=>row.primitive_id),
          reason:holes.length>1?"Multiple live NPTH Pads match one native unnumbered pad":
            holes.length===1?"Native unnumbered pad is not a single no-net NPTH record":
              "Native unnumbered no-net pad has no unique corresponding live NPTH Pad"});
        continue;
      }
      if(!native.length||!physical.length||nativeNets.length!==physicalNets.length||
          nativeNets.some((net,index)=>net!==physicalNets[index]))
        result.pad_net_mismatches.push({key,native_pad_count:native.length,physical_pad_count:physical.length,
          native_nets:native.slice().sort(),physical_nets:physical.slice().sort(),
          physical_pad_ids:physicalRows.map(row=>row.primitive_id)});
      else if(native.length!==physical.length)
        result.collapsed_duplicate_pad_instances.push({key,logical_net_count:native.length,
          distinct_logical_nets:nativeNets,physical_pad_count:physicalRows.length,
          physical_pad_ids:physicalRows.map(row=>row.primitive_id),
          explanation:"PCB-native netlist declares connectivity by component and pad number; separate physical pad primitives with that same number are retained and compared individually to the schematic net."});
    }
    return result;
  };
  const resolveLibraryBindings = async (api, expected) => {
    const required=new Map();
    for(const component of expected.components){
      const key=JSON.stringify([component.device_uuid,component.footprint_uuid]);
      if(!required.has(key))required.set(key,{device_uuid:component.device_uuid,footprint_uuid:component.footprint_uuid});
    }
    if(required.size>128)return {ok:false,reason:"Exact library-pair inventory exceeds the local limit"};
    if(typeof api.lib_Device?.get!=="function"||typeof api.lib_Footprint?.get!=="function"||
        typeof api.lib_LibrariesList?.getProjectLibraryUuid!=="function"||
        typeof api.lib_LibrariesList?.getSystemLibraryUuid!=="function")
      return {ok:false,reason:"Exact Device/Footprint library readers are unavailable"};
    const projectLibrary=await api.lib_LibrariesList.getProjectLibraryUuid();
    const systemLibrary=await api.lib_LibrariesList.getSystemLibraryUuid();
    const rows=[];
    for(const pair of required.values()){
      let device=null,footprint=null;
      try{device=await api.lib_Device.get(pair.device_uuid);}catch(_){}
      if(!device&&projectLibrary)try{device=await api.lib_Device.get(pair.device_uuid,projectLibrary);}catch(_){}
      if(!device&&systemLibrary)try{device=await api.lib_Device.get(pair.device_uuid,systemLibrary);}catch(_){}
      if(projectLibrary)try{footprint=await api.lib_Footprint.get(pair.footprint_uuid,projectLibrary);}catch(_){}
      if(!footprint&&systemLibrary)try{footprint=await api.lib_Footprint.get(pair.footprint_uuid,systemLibrary);}catch(_){}
      if(!footprint)try{footprint=await api.lib_Footprint.get(pair.footprint_uuid);}catch(_){}
      const deviceId=device?.uuid??null,footprintId=footprint?.uuid??null;
      const association=device?.association??{};
      const associated=Array.isArray(association.footprints)?association.footprints.map(item=>({
        uuid:item?.uuid??null,libraryUuid:item?.libraryUuid??null,name:item?.name??null,isPrimary:item?.isPrimary??null
      })):[{uuid:association.footprintUuid??association.footprint?.uuid??null,
        libraryUuid:association.footprint?.libraryUuid??null,name:association.footprint?.name??null,isPrimary:true}];
      const primary=association.footprintUuid??association.footprint?.uuid??
        (Array.isArray(association.footprints)?association.footprints.find(item=>item?.isPrimary)?.uuid:null)??null;
      rows.push({device_uuid:pair.device_uuid,footprint_uuid:pair.footprint_uuid,
        device_found:deviceId===pair.device_uuid,footprint_found:footprintId===pair.footprint_uuid,
        device_name:device?.name??null,footprint_name:footprint?.name??null,
        device_library_uuid:device?.libraryUuid??null,footprint_library_uuid:footprint?.libraryUuid??null,
        associated_footprints:associated,device_primary_footprint_uuid:primary,
        requested_footprint_is_device_bound:associated.some(item=>item.uuid===pair.footprint_uuid)});
    }
    return {ok:true,pairs:rows,required_pair_count:rows.length,
      unresolved_device_count:rows.filter(row=>!row.device_found).length,
      unresolved_footprint_count:rows.filter(row=>!row.footprint_found).length,
      explicit_schematic_footprint_override_count:rows.filter(row=>row.footprint_found&&!row.requested_footprint_is_device_bound).length};
  };
  const compare = (expected, actual, schematicNoConnects) => {
    const result={missing_components:[],extra_components:[],missing_pads:[],extra_pads:[],net_mismatches:[],
      unexplained_nc:[],footprint_binding_anomalies:[],unexplained_extra_pads:[],footprint_binding_overrides:[],
      duplicate_physical_pad_numbers:[],mechanical_pads:[],special_pads:[],native_pcb_netlist_physical_pad_mismatches:[],diagnostics:[]};
    result.malformed_source_components=expected.malformed;
    result.duplicate_source_designators=expected.duplicate_designators;
    result.conflicting_source_pin_nets=expected.conflicting_pin_nets;
    result.excluded_schematic_components=expected.excluded_components;
    const sourceByKey=new Map(expected.components.map(row=>[JSON.stringify([row.unique_id,row.designator]),row]));
    const liveByKey=new Map();
    for(const component of actual.components){
      const key=JSON.stringify([component.unique_id,component.designator]);
      if(liveByKey.has(key))result.diagnostics.push(`Duplicate live component identity: ${component.designator}/${component.unique_id}`);
      liveByKey.set(key,component);
    }
    for(const [key,row] of sourceByKey)if(!liveByKey.has(key))result.missing_components.push({designator:row.designator,unique_id:row.unique_id});
    for(const [key,row] of liveByKey)if(!sourceByKey.has(key))result.extra_components.push({designator:row.designator,unique_id:row.unique_id});
    for(const row of expected.components){
      const live=liveByKey.get(JSON.stringify([row.unique_id,row.designator]));
      if(!live)continue;
      if(live.device_uuid!==row.device_uuid||live.footprint_uuid!==row.footprint_uuid)
        result.footprint_binding_anomalies.push({designator:row.designator,unique_id:row.unique_id,
          schematic_device_uuid:row.device_uuid,pcb_device_uuid:live.device_uuid,
          schematic_footprint_uuid:row.footprint_uuid,pcb_footprint_uuid:live.footprint_uuid});
    }
    const physicalByKey=new Map();
    const padIds=new Set();
    const knownNets=new Set(expected.components.flatMap(row=>row.pins.map(pin=>pin.net).filter(Boolean)));
    for(const pad of actual.pads){
      if(!pad.component_id){
        const mechanical=!!pad.hole&&!pad.metallization&&!pad.net;
        const special=!!pad.special_pad&&!pad.net;
        const markedSpecial=[1,2,"TEST","MARK_POINT"].includes(pad.pad_type)&&knownNets.has(pad.net);
        const item={designator:null,unique_id:null,pad_number:pad.pad_number,physical_pad_id:pad.primitive_id,
          net:pad.net,pad_type:pad.pad_type,hole:pad.hole,metallization:pad.metallization,special_pad:pad.special_pad};
        result.extra_pads.push(item);
        if(!mechanical&&!special&&!markedSpecial)result.unexplained_extra_pads.push(item);
        if(mechanical)result.mechanical_pads.push({pad_number:pad.pad_number,primitive_id:pad.primitive_id,
          hole:pad.hole,metallization:pad.metallization,standalone:true});
        if(special||markedSpecial)result.special_pads.push({pad_number:pad.pad_number,primitive_id:pad.primitive_id,
          pad_type:pad.pad_type,special_pad:pad.special_pad,net:pad.net,standalone:true});
        continue;
      }
      if(pad.parent_component_id!==pad.component_id)result.diagnostics.push(`Physical pad parent mismatch: ${pad.primitive_id}`);
      if(padIds.has(pad.primitive_id))result.diagnostics.push(`Duplicate physical pad ID: ${pad.primitive_id}`);
      padIds.add(pad.primitive_id);
      const key=JSON.stringify([pad.unique_id,pad.designator,pad.pad_number]);
      if(!physicalByKey.has(key))physicalByKey.set(key,[]);
      physicalByKey.get(key).push(pad);
      if(pad.hole&&!pad.metallization&&!pad.net)result.mechanical_pads.push({designator:pad.designator,pad_number:pad.pad_number,primitive_id:pad.primitive_id});
      if(pad.special_pad||![0,"NORMAL","PAD"].includes(pad.pad_type))result.special_pads.push({designator:pad.designator,pad_number:pad.pad_number,primitive_id:pad.primitive_id,pad_type:pad.pad_type});
    }
    for(const [key,pads] of physicalByKey){
      if(pads.length>1)result.duplicate_physical_pad_numbers.push({designator:pads[0].designator,pad_number:pads[0].pad_number,count:pads.length,physical_pad_ids:pads.map(pad=>pad.primitive_id)});
      if(!expected.expected_physical_pad_net_map.has(key)){
        for(const pad of pads){
          const mechanical=!!pad.hole&&!pad.metallization&&!pad.net;
          const special=!!pad.special_pad&&!pad.net;
          const markedSpecial=[1,2,"TEST","MARK_POINT"].includes(pad.pad_type)&&knownNets.has(pad.net);
          const item={designator:pad.designator,unique_id:pad.unique_id,pad_number:pad.pad_number,
            physical_pad_id:pad.primitive_id,net:pad.net,pad_type:pad.pad_type,hole:pad.hole,
            metallization:pad.metallization,special_pad:pad.special_pad};
          result.extra_pads.push(item);
          if(!mechanical&&!special&&!markedSpecial)result.unexplained_extra_pads.push(item);
        }
      }
    }
    for(const source of expected.expected_physical_pad_net_map.values()){
      const key=JSON.stringify([source.unique_id,source.designator,source.pin_number]);
      const pads=physicalByKey.get(key)||[];
      if(!pads.length){result.missing_pads.push({designator:source.designator,unique_id:source.unique_id,pin_number:source.pin_number});continue;}
      if(source.nets.size!==1){result.diagnostics.push(`Conflicting schematic nets for ${source.designator}/${source.pin_number}`);continue;}
      const expectedNet=[...source.nets][0];
      for(const pad of pads)if((pad.net||null)!==expectedNet)result.net_mismatches.push({
        designator:source.designator,unique_id:source.unique_id,pin_number:source.pin_number,
        physical_pad_id:pad.primitive_id,schematic_net:expectedNet,pcb_net:pad.net||null});
      if(expectedNet===null){
        const noConnect=schematicNoConnects.get(JSON.stringify([source.unique_id,source.designator,source.pin_number]));
        if(noConnect!==true)result.unexplained_nc.push({designator:source.designator,unique_id:source.unique_id,pin_number:source.pin_number,
          reason:"Native schematic pin has no net and has no explicit No-Connect marker"});
      }
    }
    return result;
  };
  const validateImportedBoard = async (api, target, options={}) => {
    const schematic=await readNativeSchematicNetlist(api,target.project_uuid,target.pcb_uuid,target.schematic_uuid);
    if(schematic.ok!==true)return {ok:false,status:schematic.status??"unsupported",reason:schematic.reason};
    const expected=expectedInventory(schematic.netlist);
    if(expected.malformed.length||expected.duplicate_designators.length||expected.conflicting_pin_nets.length||
        !expected.expected_component_count||!expected.expected_pin_count)
      return {ok:false,status:"invalid_source_inventory",source_inventory:{
        component_count:expected.expected_component_count,pin_count:expected.expected_pin_count,
        malformed:expected.malformed,duplicate_designators:expected.duplicate_designators,
        conflicting_pin_nets:expected.conflicting_pin_nets,excluded_components:expected.excluded_components}};
    const opened=await api.dmt_EditorControl.openDocument(target.pcb_uuid);
    if(typeof opened!=="string"||!opened||await api.dmt_EditorControl.activateDocument(opened)!==true||
        await api.dmt_EditorControl.waitForDocumentReady(opened,30000)!==true)
      return {ok:false,status:"unavailable",reason:"Exact target PCB could not be restored after native source-netlist capture"};
    const focus=await api.dmt_SelectControl.getCurrentDocumentInfo();
    const project=await api.dmt_Project.getCurrentProjectInfo();
    if(project?.uuid!==target.project_uuid||focus?.uuid!==target.pcb_uuid||
        focus?.parentProjectUuid!==project.uuid||focus?.documentType!==3)
      return {ok:false,status:"target_mismatch",reason:"Exact project/PCB focus was not restored"};
    const actual=await readPhysicalComponents(api);
    if(actual.ok!==true)return {ok:false,status:"unsupported",reason:actual.reason,component:actual.component};
    const noConnect=await readNoConnects(api,target.project_uuid,target.pcb_uuid,target.schematic_uuid,schematic.pages);
    if(noConnect.ok!==true)return {ok:false,status:"unsupported",reason:noConnect.reason,conflicts:noConnect.conflicts};
    const schematicNetlistRecheck=await readNativeSchematicNetlist(api,target.project_uuid,target.pcb_uuid,target.schematic_uuid);
    if(schematicNetlistRecheck.ok!==true||schematicNetlistRecheck.netlist_sha256!==schematic.netlist_sha256)
      return {ok:false,status:"source_changed",reason:"Schematic native netlist changed while page Pins/No-Connect states were captured",
        initial_schematic_netlist_sha256:schematic.netlist_sha256,
        rechecked_schematic_netlist_sha256:schematicNetlistRecheck.netlist_sha256??null};
    const pcbRestore=await api.dmt_EditorControl.openDocument(target.pcb_uuid);
    if(typeof pcbRestore!=="string"||!pcbRestore||await api.dmt_EditorControl.activateDocument(pcbRestore)!==true||
        await api.dmt_EditorControl.waitForDocumentReady(pcbRestore,30000)!==true)
      return {ok:false,status:"unavailable",reason:"Target PCB could not be restored after schematic netlist consistency check"};
    const restoredFocus=await api.dmt_SelectControl.getCurrentDocumentInfo();
    if(restoredFocus?.uuid!==target.pcb_uuid||restoredFocus?.parentProjectUuid!==target.project_uuid||restoredFocus?.documentType!==3)
      return {ok:false,status:"target_mismatch",reason:"PCB focus differs after schematic netlist consistency check"};
    const pcbNative=await readNativePcbNetlist(api,target.project_uuid);
    if(pcbNative.ok!==true)return {ok:false,status:pcbNative.status??"unsupported",reason:pcbNative.reason};
    const comparison=compare(expected,actual,noConnect.states);
    const nativePcbComparison=compareNativePcbNetlist(expected,pcbNative.netlist,actual);
    const library=options.resolveLibraries===false?
      {ok:true,pairs:[],required_pair_count:0,unresolved_device_count:0,unresolved_footprint_count:0,
        explicit_schematic_footprint_override_count:0,skipped_after_reopen:true}:
      await resolveLibraryBindings(api,expected);
    if(library.ok!==true)return {ok:false,status:"unsupported",reason:library.reason};
    const libraryByPair=new Map(library.pairs.map(row=>[
      JSON.stringify([row.device_uuid,row.footprint_uuid]),row]));
    for(const component of expected.components){
      const pair=libraryByPair.get(JSON.stringify([component.device_uuid,component.footprint_uuid]));
      if(library.skipped_after_reopen)continue;
      if(!pair||!pair.device_found||!pair.footprint_found){
        comparison.footprint_binding_anomalies.push({designator:component.designator,unique_id:component.unique_id,
          reason:"Exact Device or Footprint UUID did not resolve in the EDA project/system libraries",
          device_found:pair?.device_found??false,footprint_found:pair?.footprint_found??false});
      }else if(!pair.requested_footprint_is_device_bound){
        comparison.footprint_binding_overrides.push({designator:component.designator,unique_id:component.unique_id,
          device_uuid:component.device_uuid,device_primary_footprint_uuid:pair.device_primary_footprint_uuid,
          selected_footprint_uuid:component.footprint_uuid,source_explicitly_selects_footprint:true,
          native_and_live_component_identity_match:true,
          explanation:"The schematic component explicitly stores this Footprint UUID. The PCB native netlist and live PCB component retain the same Device/Footprint pair. The Device library record reports another primary footprint."});
      }
    }
    const result={ok:true,status:"validated",project_uuid:target.project_uuid,board_name:schematic.board_name,
      schematic_uuid:target.schematic_uuid,pcb_uuid:target.pcb_uuid,
      editor_version:hasEnvironmentVersion(api)?api.sys_Environment.getEditorCurrentVersion():null,
      schematic_native_netlist:{sha256:schematic.netlist_sha256,bytes:schematic.netlist_bytes},
      schematic_native_netlist_recheck:{sha256:schematicNetlistRecheck.netlist_sha256,bytes:schematicNetlistRecheck.netlist_bytes},
      schematic_connectivity_signature:await connectivitySignature(schematic.netlist),
      schematic_page_source_hashes:noConnect.page_source_hashes,
      pcb_native_netlist:{sha256:pcbNative.netlist_sha256,bytes:pcbNative.netlist_bytes},
      counts:{expected_components:expected.expected_component_count,schematic_pin_entries:expected.expected_pin_count,
        native_pcb_components:Object.keys(pcbNative.netlist.components).length,live_pcb_components:actual.components.length,
        live_physical_pads:actual.pads.length,explicit_no_connect_pins:noConnect.explicit_no_connect_count,
        excluded_schematic_components:expected.excluded_components.length,
        exact_device_footprint_pairs:library.required_pair_count,
        explicitly_selected_footprint_overrides:library.explicit_schematic_footprint_override_count},
      device_footprint_pairs:[...new Map(expected.components.map(component=>[
        JSON.stringify([component.device_uuid,component.footprint_uuid]),
        {device_uuid:component.device_uuid,footprint_uuid:component.footprint_uuid}])).values()],
      schematic_to_live_pcb:comparison,native_pcb_to_live_physical_padnet:nativePcbComparison};
    const failureKeys=["missing_components","extra_components","missing_pads","unexplained_extra_pads","net_mismatches",
      "unexplained_nc","footprint_binding_anomalies","diagnostics","malformed_source_components",
      "duplicate_source_designators","conflicting_source_pin_nets"];
    const schematicPass=failureKeys.every(key=>!comparison[key]?.length);
    const pcbPass=["missing_components","extra_components","pad_net_mismatches","wrong_device_footprint","diagnostics"]
      .every(key=>!nativePcbComparison[key]?.length);
    result.comparison_status=schematicPass&&pcbPass?"pass":"fail";
    return result;
  };
  const hasEnvironmentVersion=api=>typeof api?.sys_Environment?.getEditorCurrentVersion==="function";
  const readNoConnects = async (api, projectUuid, pcbUuid, schematicUuid, pages) => {
    if(!hasNoConnectApi(api))return {ok:false,reason:"Schematic component/pin No-Connect readers are unavailable"};
    const states=new Map(),conflicts=[],pageSourceHashes=[];
    for(const page of pages){
      const tab=await api.dmt_EditorControl.openDocument(page.uuid);
      if(typeof tab!=="string"||!tab||await api.dmt_EditorControl.activateDocument(tab)!==true||
          await api.dmt_EditorControl.waitForDocumentReady(tab,30000)!==true)
        return {ok:false,reason:`Schematic page could not be activated: ${page.uuid}`};
      const focus=await api.dmt_SelectControl.getCurrentDocumentInfo();
      if(focus?.uuid!==page.uuid||focus?.parentProjectUuid!==projectUuid||focus?.documentType!==1)
        return {ok:false,reason:`Schematic page focus differs from its registered UUID: ${page.uuid}`};
      if(typeof api.sys_FileManager?.getDocumentSource!=="function")
        return {ok:false,reason:"Schematic document source reader is unavailable for page-snapshot verification"};
      const sourceBefore=await api.sys_FileManager.getDocumentSource();
      const stableBefore=stableSchematicSource(sourceBefore,page.uuid);
      const components=await api.sch_PrimitiveComponent.getAll();
      if(!Array.isArray(components)||components.length>2000)return {ok:false,reason:"Schematic page component inventory is invalid"};
      let pagePinCount=0;
      for(const component of components){
        if(typeof component.getAllPins!=="function")return {ok:false,reason:"Schematic component pin reader is absent"};
        const designator=read(component,"getState_Designator"),uniqueId=read(component,"getState_UniqueId");
        const pins=await component.getAllPins();
        if(!Array.isArray(pins)||pins.length>10000)return {ok:false,reason:"Schematic pin inventory is invalid"};
        pagePinCount+=pins.length;
        for(const pin of pins){
          const number=read(pin,"getState_PinNumber"),noConnected=read(pin,"getState_NoConnected");
          if(typeof designator!=="string"||!designator)continue;
          if(typeof uniqueId!=="string"||!uniqueId||typeof number!=="string"||!number)
            return {ok:false,reason:"Designated schematic pin lacks exact component UUID or pin identity",designator};
          const key=JSON.stringify([uniqueId,designator,number]);
          const state=typeof noConnected==="boolean"?noConnected:null;
          if(states.has(key)&&states.get(key)!==state)conflicts.push({designator,unique_id:uniqueId,pin_number:number});
          else states.set(key,state);
        }
      }
      const sourceAfter=await api.sys_FileManager.getDocumentSource();
      const stableAfter=stableSchematicSource(sourceAfter,page.uuid);
      if(stableBefore!==stableAfter)return {ok:false,reason:`Schematic page source changed during Pin/NC capture: ${page.uuid}`};
      pageSourceHashes.push({page_uuid:page.uuid,page_name:page.name??null,
        source_sha256:await sha256(stableBefore),pin_count:pagePinCount});
    }
    const tab=await api.dmt_EditorControl.openDocument(pcbUuid);
    if(typeof tab!=="string"||!tab||await api.dmt_EditorControl.activateDocument(tab)!==true||
        await api.dmt_EditorControl.waitForDocumentReady(tab,30000)!==true)
      return {ok:false,reason:"The target PCB could not be restored after No-Connect capture"};
    const focus=await api.dmt_SelectControl.getCurrentDocumentInfo();
    if(focus?.uuid!==pcbUuid||focus?.parentProjectUuid!==projectUuid||focus?.documentType!==3)
      return {ok:false,reason:"Target PCB focus could not be restored after No-Connect capture"};
    if(conflicts.length)return {ok:false,reason:"Schematic pages disagree about No-Connect state",conflicts};
    return {ok:true,states,explicit_no_connect_count:[...states.values()].filter(value=>value===true).length,
      page_source_hashes:pageSourceHashes};
  };
  const hasNoConnectApi=api=>typeof api?.sch_PrimitiveComponent?.getAll==="function"&&
    typeof api?.dmt_EditorControl?.openDocument==="function"&&typeof api?.dmt_EditorControl?.activateDocument==="function"&&
    typeof api?.dmt_EditorControl?.waitForDocumentReady==="function"&&typeof api?.dmt_SelectControl?.getCurrentDocumentInfo==="function";
  return {fail,read,readNativeSchematicNetlist,expectedInventory,stablePcbSourceSignature,readPhysicalComponents,
    readNativePcbNetlist,compareNativePcbNetlist,resolveLibraryBindings,compare,
    readNoConnects,validateImportedBoard};
})();
