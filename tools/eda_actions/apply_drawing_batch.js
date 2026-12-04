// A reviewed drawing plan applies at most 20 operations. A separately verified full-placement candidate may use one group of up to 64 component placements.
let groupId = null, committed = false, baseline = null, stage="preflight", placementDiagnostics=null,padTransformDiagnostic=null;
const finite = v => typeof v === "number" && Number.isFinite(v) && Math.abs(v) <= 1000000;
const close = (x,y) => Number.isFinite(x) && Number.isFinite(y) && Math.abs(x-y) <= 0.00001;
const closePhysicalPad = (x,y) => Number.isFinite(x) && Number.isFinite(y) && Math.abs(x-y) <= 0.15;
const padNumberKey = value => value == null || value === "" ? null : String(value);
const padNumberCounts = pads => {
  const counts = new Map();
  for (const pad of pads) {
    const key = JSON.stringify(padNumberKey(pad?.number));
    counts.set(key, (counts.get(key) ?? 0) + 1);
  }
  return counts;
};
const samePadNumberInventory = (expected, actual) => {
  const expectedCounts = padNumberCounts(expected), actualCounts = padNumberCounts(actual);
  return expectedCounts.size === actualCounts.size &&
    [...expectedCounts].every(([key,count]) => actualCounts.get(key) === count);
};
const nativePadShapeSignature = value => {
  if(!Array.isArray(value)||![3,4].includes(value.length)||
      !value.slice(1,3).every(finite)||value[1]<=0||value[2]<=0)return null;
  const [kind,width,height]=value;
  if(value.length===4&&(kind!=='RECT'||value[3]!==0))return null;
  const shape=kind==='ELLIPSE'&&Math.abs(width-height)<=1e-6?'ROUND':kind;
  return {shape,size:[width,height].sort((a,b)=>a-b)};
};
const padGeometryMatches = (expected, actual, tolerance=0.15) => {
  if(!expected||Object.keys(expected).sort().join(',')!==
      'hole_diameter_mil,metallization,shape,size_mil'||
      !['RECT','ROUND','OVAL'].includes(expected.shape)||!Array.isArray(expected.size_mil)||
      expected.size_mil.length!==2||!expected.size_mil.every(finite)||
      expected.size_mil.some(value=>value<=0)||typeof expected.metallization!=='boolean')return false;
  const signature=nativePadShapeSignature(actual?.pad_shape);
  if(!signature||signature.shape!==expected.shape||typeof actual?.metallization!=='boolean'||
      expected.size_mil.map(Number).sort((a,b)=>a-b)
        .some((size,index)=>Math.abs(size-signature.size[index])>tolerance))return false;
  if(expected.hole_diameter_mil===null)return actual?.hole===null;
  if(actual.metallization!==expected.metallization||!finite(expected.hole_diameter_mil)||
      expected.hole_diameter_mil<=0||!Array.isArray(actual?.hole))return false;
  let conservativeHoleSize=null;
  if(actual.hole.length===2&&['ROUND','CIRCLE'].includes(actual.hole[0])&&finite(actual.hole[1])&&actual.hole[1]>0)
    conservativeHoleSize=actual.hole[1];
  else if(actual.hole.length===3&&actual.hole[0]==='OVAL'&&actual.hole.slice(1).every(finite)&&actual.hole.slice(1).every(value=>value>0))
    conservativeHoleSize=Math.max(actual.hole[1],actual.hole[2]);
  return conservativeHoleSize!==null&&Math.abs(conservativeHoleSize-expected.hole_diameter_mil)<=tolerance;
};
const sameNativePadGeometry = (left,right) => left.metallization===right.metallization &&
  JSON.stringify(left.pad_shape)===JSON.stringify(right.pad_shape) && JSON.stringify(left.hole)===JSON.stringify(right.hole);
const padPositionsMatch = (expected, actual, tolerance=0.15) => {
  if(!Array.isArray(expected)||!Array.isArray(actual)||expected.length!==actual.length)return false;
  const actualById=new Map();
  for(const pad of actual){
    if(!pad||typeof pad.id!=='string'||!pad.id||actualById.has(pad.id))return false;
    actualById.set(pad.id,pad);
  }
  const expectedIds=new Set();
  for(const row of expected){
    if(!row||Object.keys(row).sort().join(',')!==
        'geometry,native_pad_id,number,source_pad_id,x,y'||
        typeof row.source_pad_id!=='string'||!row.source_pad_id||
        typeof row.native_pad_id!=='string'||!row.native_pad_id||expectedIds.has(row.native_pad_id)||
        (row.number!==null&&typeof row.number!=='string')||!finite(row.x)||!finite(row.y))return false;
    expectedIds.add(row.native_pad_id);
    const pad=actualById.get(row.native_pad_id);
    if(!pad||padNumberKey(row.number)!==padNumberKey(pad.number)||
        !padGeometryMatches(row.geometry,pad)||!Number.isFinite(pad.x)||!Number.isFinite(pad.y)||
        Math.hypot(pad.x-row.x,pad.y-row.y)>tolerance)return false;
  }
  return expectedIds.size===actualById.size;
};
const sameLibraryIdentity = (left,right) => (left?.uuid??null)===(right?.uuid??null) &&
  (left?.libraryUuid??null)===(right?.libraryUuid??null);
const polygonPoints = value => {
  let source;
  try {
    source=Array.isArray(value) ? value : Number.isInteger(value?.length) ?
      Array.from({length:value.length},(_,index)=>value[index]) : null;
  } catch (_) { return null; }
  if (!Array.isArray(source) || source.length<7 || source[2]!=="L" || (source.length-3)%2!==0)
    return null;
  const points=[[source[0],source[1]]];
  for(let index=3;index<source.length;index+=2)points.push([source[index],source[index+1]]);
  if(points.some(point=>!point.every(Number.isFinite)))return null;
  if(close(points[0][0],points.at(-1)[0])&&close(points[0][1],points.at(-1)[1]))points.pop();
  return points;
};
const sameClosedPolygon = (expectedSource,actualSource) => {
  const expected=polygonPoints(expectedSource),actual=polygonPoints(actualSource);
  if(!expected||!actual||expected.length!==actual.length)return false;
  for(let offset=0;offset<actual.length;offset++){
    for(const direction of [1,-1]){
      if(expected.every((point,index)=>{
        const other=actual[(offset+direction*index+actual.length)%actual.length];
        return close(point[0],other[0])&&close(point[1],other[1]);
      }))return true;
    }
  }
  return false;
};
const errorDetail = error => {
  const redact = (value, depth=0) => {
    if (depth > 2 || value == null) return value ?? null;
    if (typeof value === "string") return value.slice(0,240);
    if (typeof value === "number" || typeof value === "boolean") return value;
    if (Array.isArray(value)) return value.slice(0,8).map(item=>redact(item,depth+1));
    if (typeof value !== "object") return String(value).slice(0,240);
    const result={};
    for (const key of Object.keys(value).slice(0,12)) {
      if (/token|password|secret|authorization|cookie|credential|stack/i.test(key)) continue;
      try { result[key]=redact(value[key],depth+1); } catch (_) { result[key]="[unavailable]"; }
    }
    return result;
  };
  const fields = {};
  for (const key of ["name","message","code","status","reason","statusCode"]) {
    let value;
    try { value=error?.[key]; } catch (_) { continue; }
    if (value !== undefined) fields[key] = redact(value);
  }
  if (Object.keys(fields).length) return JSON.stringify(fields).slice(0,500);
  try { return String(error).slice(0,240); } catch (_) { return "Unknown EDA error"; }
};
try {
  const placementProfile = a.operation_profile === "placement_candidate";
  if (a.operation_profile !== undefined && !placementProfile)
    return fail("rejected","Unsupported drawing operation profile");
  if (placementProfile && !/^[0-9a-f]{20}$/.test(a.placement_candidate_id ?? ""))
    return fail("rejected","Placement candidate identity is invalid");
  if (placementProfile && (!Array.isArray(a.expected_component_ids) ||
      a.expected_component_ids.some(id=>typeof id!=="string"||!/^[A-Za-z0-9_-]{1,128}$/.test(id)) ||
      new Set(a.expected_component_ids).size!==a.expected_component_ids.length))
    return fail("rejected","Placement candidate component identity list is invalid");
  const maximumOperations = placementProfile ? 64 : 20;
  if (!Array.isArray(a.operations) || a.operations.length < 1 || a.operations.length > maximumOperations)
    return fail("rejected",`Batch must contain 1..${maximumOperations} operations`);
  if (placementProfile && a.operations.some(operation => operation?.kind !== "place_on_layer"))
    return fail("rejected","Placement-candidate groups may contain only place_on_layer operations");
  for (const m of ["beginCommandGroup","commitCommandGroup","rollbackCommandGroup"]) need("pcb_Document",m);
  if (placementProfile) {
    need("pcb_Document","save");
    need("dmt_Project","getCurrentProjectInfo");
    need("dmt_Project","waitForReady");
    need("dmt_SelectControl","getCurrentDocumentInfo");
  }
  baseline = await capture();
  if (baseline.source_sha256 !== a.expected_source_sha256)
    return fail("rejected","PCB changed since preview; prepare a new plan");
  if (placementProfile && a.operations.length !== baseline.components.length)
    return fail("rejected","Placement candidate must cover the complete exact PCB component inventory");
  if (placementProfile && (a.expected_component_ids.length !== baseline.components.length ||
      JSON.stringify([...a.expected_component_ids].sort()) !== JSON.stringify(baseline.components.map(component=>component.id).sort()) ||
      JSON.stringify(a.operations.map(operation=>operation.component_id).sort()) !== JSON.stringify(a.expected_component_ids.slice().sort())))
    return fail("rejected","Placement candidate operation IDs differ from the complete expected component inventory");
  const beforeComponents = new Map(baseline.components.map(c => [c.id,c]));
  const signal = id => baseline.layers.some(l => l.id === id && l.type === "SIGNAL" && [1,2].includes(l.layerStatus) && l.locked === false);
  const net = n => typeof n === "string" && n.length > 0 && baseline.nets.includes(n);
  const moved = new Set();
  const resolvedFootprints = new Map();
  let outlineCount = 0;
  for (const op of a.operations) {
    if (op.kind === "move" || op.kind === "place" || op.kind === "place_on_layer") {
      const c = beforeComponents.get(op.component_id);
      if (!c || c.locked !== false || moved.has(c.id) || !finite(op.x) || !finite(op.y))
        throw new Error("Invalid, duplicate or locked component placement");
      const currentLayer = baseline.layers.find(l => l.id === c.layer);
      if (!currentLayer ||
          !( ["TOP","BOTTOM"].includes(currentLayer.type) ||
             ([1,2].includes(currentLayer.id) && currentLayer.type === "SIGNAL")) ||
          currentLayer.layerStatus === 0 || currentLayer.locked !== false)
        throw new Error("Placement requires an enabled, unlocked component side");
      if ((op.kind === "place" || op.kind === "place_on_layer") &&
          (!finite(op.rotation) || op.rotation < 0 || op.rotation >= 360))
        throw new Error("Placement rotation is outside 0..359.999 degrees");
      if (op.kind === "place_on_layer") {
        const destination=baseline.layers.find(layer=>layer.id===op.layer);
        if(!Number.isInteger(op.layer)||![1,2].includes(op.layer)||!destination||
            !["TOP","BOTTOM","SIGNAL"].includes(destination.type)||destination.layerStatus===0||destination.locked!==false)
          throw new Error("Layer placement requires an enabled, unlocked top or bottom copper layer");
        if(op.layer!==c.layer&&!placementProfile)
          throw new Error("Side-changing placement requires source-bound physical Pad coordinates");
        const region=a.constraints?.region;
        if(!Array.isArray(region)||region.length!==4||!region.every(finite)||region[0]>=region[2]||region[1]>=region[3])
          throw new Error("Layer placement requires the exact planned drawing region");
        if (placementProfile) {
          const rows=op.expected_pad_positions;
          if(!Array.isArray(rows)||rows.length!==c.pads.length||
              rows.some(row=>!row||Object.keys(row).sort().join(",")!=="geometry,native_pad_id,number,source_pad_id,x,y"||
                typeof row.source_pad_id!=="string"||!row.source_pad_id||
                typeof row.native_pad_id!=="string"||!row.native_pad_id||
                (row.number!==null&&typeof row.number!=="string")||!finite(row.x)||!finite(row.y))||
              new Set(rows.map(row=>row.source_pad_id)).size!==rows.length||
              new Set(rows.map(row=>row.native_pad_id)).size!==rows.length)
            throw new Error("Placement candidate requires exact source-derived geometry and coordinates for every physical Pad");
          const baselinePads=new Map(c.pads.map(pad=>[pad.id,pad]));
          if(baselinePads.size!==c.pads.length||rows.some(row=>{
            const pad=baselinePads.get(row.native_pad_id);
            return !pad||padNumberKey(row.number)!==padNumberKey(pad.number)||
              !padGeometryMatches(row.geometry,pad);
          }))
            throw new Error("Source Footprint shape, size, hole, or plating differs from the observed native target Pad");
          if(!samePadNumberInventory(rows,c.pads))
            throw new Error("Source Footprint and native target Pad-number inventories differ");
          if(rows.some(row=>row.x<region[0]||row.x>region[2]||row.y<region[1]||row.y>region[3]))
            throw new Error("Source-derived physical Pad coordinate exceeds the target board region");
        }
      }
      moved.add(c.id); need("pcb_PrimitiveComponent","modify"); need("pcb_PrimitiveComponent","get");
      if (op.kind === "place" || op.kind === "place_on_layer") need("sys_Math","rotate");
    } else if (op.kind === "line") {
      if (!net(op.net) || !signal(op.layer) || ![op.x1,op.y1,op.x2,op.y2,op.width].every(finite) || op.width <= 0 || (op.x1 === op.x2 && op.y1 === op.y2))
        throw new Error("Invalid net/layer/line geometry");
      need("pcb_PrimitiveLine","create"); need("pcb_PrimitiveLine","get");
    } else if (op.kind === "via") {
      if (!net(op.net) || ![op.x,op.y,op.hole,op.diameter].every(finite) || op.hole <= 0 || op.diameter <= op.hole)
        throw new Error("Invalid through via");
      need("pcb_PrimitiveVia","create"); need("pcb_PrimitiveVia","get");
    } else if (op.kind === "outline" || op.kind === "replace_outline") {
      const replaces=op.kind==="replace_outline";
      outlineCount++;
      if (outlineCount > 1 || baseline.outline_primitive_ids === null)
        throw new Error("Only one exact board outline operation is allowed per batch");
      if (replaces ? baseline.outline_primitive_ids.length!==1 ||
          !baseline.outline_primitive_ids.includes(op.primitive_id) :
          baseline.outline_primitive_ids.length!==0)
        throw new Error("Board outline create/replace identity differs from the verified baseline");
      if(replaces&&!/^[A-Za-z0-9_-]{1,64}$/.test(op.primitive_id))
        throw new Error("Board outline replacement requires its exact primitive identity");
      if (!baseline.outline_layer || baseline.outline_layer.id !== 11 || baseline.outline_layer.locked !== false || baseline.outline_layer.layerStatus === 0)
        throw new Error("Board outline layer 11 must be enabled and unlocked");
      if (!Array.isArray(op.points) || op.points.length < 5 || op.points.length > 64 ||
          op.points.some(point => !Array.isArray(point) || point.length !== 2 || !point.every(finite)) ||
          !finite(op.width) || op.width < 0.1 || op.width > 10)
        throw new Error("Invalid closed board outline polygon");
      if (op.points[0][0] !== op.points.at(-1)[0] || op.points[0][1] !== op.points.at(-1)[1])
        throw new Error("Board outline must explicitly return to its first point");
      const cross=(p,q,r)=>(q[0]-p[0])*(r[1]-p[1])-(q[1]-p[1])*(r[0]-p[0]);
      const on=(p,q,r)=>Math.min(p[0],q[0])-1e-8<=r[0]&&r[0]<=Math.max(p[0],q[0])+1e-8&&
        Math.min(p[1],q[1])-1e-8<=r[1]&&r[1]<=Math.max(p[1],q[1])+1e-8;
      let area=0;
      for(let i=0;i<op.points.length-1;i++){
        const p=op.points[i],q=op.points[i+1];
        if(p[0]===q[0]&&p[1]===q[1])throw new Error("Board outline has a zero-length edge");
        area+=p[0]*q[1]-q[0]*p[1];
        for(let j=i+1;j<op.points.length-1;j++){
          if(j===i+1||(i===0&&j===op.points.length-2))continue;
          const r=op.points[j],s=op.points[j+1],o1=cross(p,q,r),o2=cross(p,q,s),o3=cross(r,s,p),o4=cross(r,s,q);
          if(o1*o2<0&&o3*o4<0||Math.abs(o1)<1e-8&&on(p,q,r)||Math.abs(o2)<1e-8&&on(p,q,s)||
             Math.abs(o3)<1e-8&&on(r,s,p)||Math.abs(o4)<1e-8&&on(r,s,q))
            throw new Error("Board outline self-intersects");
        }
      }
      if(Math.abs(area)<1e-6||new Set(op.points.slice(0,-1).map(point=>point.join(","))).size<4)
        throw new Error("Board outline requires a nonzero area and at least four distinct vertices");
      need("pcb_MathPolygon","createPolygon"); need("pcb_PrimitivePolyline",replaces?"modify":"create");
      need("pcb_PrimitivePolyline","get");need("pcb_PrimitivePolyline","getAll");
    } else if(op.kind === "footprint") {
      if(!/^[0-9a-f]{16,64}$/i.test(op.library_uuid)||!/^[0-9a-f]{8,64}$/i.test(op.footprint_uuid)||
          !/^[A-Za-z][A-Za-z0-9_]*$/.test(op.designator)||!Array.isArray(op.expected_pad_numbers)||
          op.expected_pad_numbers.length>300||
          op.expected_pad_numbers.some(number=>typeof number!=="string"||!number)||op.visual_only!==true||
          ![op.x,op.y,op.rotation].every(finite)||op.rotation<0||op.rotation>=360)
        throw new Error("Invalid footprint-only visual placement identity or pose");
      const top=baseline.layers.find(layer=>layer.id===1);
      if(!top||top.layerStatus===0||top.locked!==false)throw new Error("Footprint-only visual prototype requires an enabled unlocked top layer");
      if([...beforeComponents.values()].some(component=>component.designator===op.designator)||
          a.operations.some(other=>other!==op&&other.kind==="footprint"&&other.designator===op.designator))
        throw new Error("Footprint visual prototype designator must be unique");
      need("lib_Footprint","get");need("pcb_PrimitiveComponent","create");need("pcb_PrimitiveComponent","modify");
      need("pcb_PrimitiveComponent","get");
      stage="resolve-footprint-" + op.designator;
      let footprint;
      try {
        footprint=await api.lib_Footprint.get(op.footprint_uuid,op.library_uuid);
      } catch(error) {
        throw new Error("Footprint " + op.designator + " lookup failed for " + op.footprint_uuid +
          " in library " + op.library_uuid + ": " + errorDetail(error));
      }
      await guard();
      stage="verify-footprint-library-result-" + op.designator;
      if(!footprint||footprint.uuid!==op.footprint_uuid||typeof footprint.libraryUuid!=="string"||!footprint.libraryUuid)
        throw new Error("Footprint " + op.designator + " did not resolve by exact footprint UUID and library");
      resolvedFootprints.set(op.designator,footprint);
    } else throw new Error("Unsupported operation");
  }
  if (placementProfile && moved.size !== baseline.components.length)
    throw new Error("Placement candidate did not move every exact PCB component");
  // Recheck after all asynchronous preparation, before opening a write group.
  if (await hash(await source()) !== a.expected_source_sha256) throw new Error("Baseline drift");
  const group = await api.pcb_Document.beginCommandGroup(`PCB ${a.plan_id}`);
  if (!group?.groupId) throw new Error("Could not open a command group");
  groupId = group.groupId;
  const created = [];
  for (const op of a.operations) {
    stage=`write-${op.kind}`;
    await guard();
    if (op.kind === "move" || op.kind === "place" || op.kind === "place_on_layer") {
      const props=op.kind === "move" ? {x:op.x,y:op.y} :
        op.kind === "place" ? {x:op.x,y:op.y,rotation:op.rotation} :
        {x:op.x,y:op.y,rotation:op.rotation,layer:op.layer};
      if (!await api.pcb_PrimitiveComponent.modify(op.component_id,props)) throw new Error("Placement returned no object");
    } else if (op.kind === "line") {
      const obj = await api.pcb_PrimitiveLine.create(op.net,op.layer,op.x1,op.y1,op.x2,op.y2,op.width,false);
      created.push({op,id:state(obj,"PrimitiveId")});
    } else if (op.kind === "via") {
      const obj = await api.pcb_PrimitiveVia.create(op.net,op.x,op.y,op.hole,op.diameter,0,null,null,false);
      created.push({op,id:state(obj,"PrimitiveId")});
    } else if(op.kind === "footprint") {
      const footprint=resolvedFootprints.get(op.designator);
      stage="verify-footprint-library-result-" + op.designator;
      if(!footprint||footprint.uuid!==op.footprint_uuid||typeof footprint.libraryUuid!=="string"||!footprint.libraryUuid)
        throw new Error(`Footprint ${op.designator} did not resolve by exact footprint UUID`);
      stage="create-footprint-" + op.designator;
      const obj=await api.pcb_PrimitiveComponent.create(footprint,1,op.x,op.y,op.rotation,false);
      if(!obj)throw new Error(`EDA did not create footprint ${op.designator}`);
      const id=state(obj,"PrimitiveId");
      if(!id)throw new Error(`EDA did not return a component identity for ${op.designator}`);
      stage=`set-designator-${op.designator}`;
      if(!await api.pcb_PrimitiveComponent.modify(id,{designator:op.designator}))
        throw new Error(`EDA did not set visual prototype designator ${op.designator}`);
      created.push({op,id,resolved_library_uuid:footprint.libraryUuid});
    } else if(op.kind==="outline"||op.kind==="replace_outline") {
      const source=[op.points[0][0],op.points[0][1],"L",...op.points.slice(1).flat()];
      const polygon=api.pcb_MathPolygon.createPolygon(source);
      if(!polygon)throw new Error("EDA rejected the board outline polygon");
      let obj;
      if(op.kind==="replace_outline"){
        obj=await api.pcb_PrimitivePolyline.modify(op.primitive_id,{polygon,lineWidth:op.width});
        if(!obj)throw new Error("EDA did not modify the exact registered board outline");
        created.push({op,id:op.primitive_id,polygon_source:source,replaced:true});
      }else{
        obj=await api.pcb_PrimitivePolyline.create("",11,polygon,op.width,false);
        created.push({op,id:state(obj,"PrimitiveId"),polygon_source:source,replaced:false});
      }
      if(!state(obj,"PrimitiveId"))throw new Error("EDA did not return a board outline identity");
    }
    await guard();
  }
  stage="readback";
  const after = await capture();
  // Re-read all physical pads after the requested placement transforms.
  const visualFootprints=created.filter(item=>item.op.kind==="footprint");
  if (after.components.length !== baseline.components.length+visualFootprints.length) throw new Error("Component count changed");
  for (const c of after.components) {
    const b = beforeComponents.get(c.id), op = a.operations.find(o => ["move","place","place_on_layer"].includes(o.kind) && o.component_id === c.id);
    if(!b){
      const visual=visualFootprints.find(item=>item.id===c.id)?.op;
      const createdFootprint=visualFootprints.find(item=>item.id===c.id);
      if(!visual||!createdFootprint||c.designator!==visual.designator||!close(c.x,visual.x)||!close(c.y,visual.y)||!close(c.rotation,visual.rotation)||
          c.layer!==1||c.footprint?.uuid!==visual.footprint_uuid||c.footprint?.libraryUuid!==createdFootprint.resolved_library_uuid||
          JSON.stringify(c.pads.map(pad=>pad.number).sort())!==JSON.stringify([...visual.expected_pad_numbers].sort())||
          c.device!=null)
        throw new Error("Visual-only footprint device/pose/physical-pad readback mismatch");
      continue;
    }
    const targetX=op?.x ?? b.x,targetY=op?.y ?? b.y,
      targetRotation=["place","place_on_layer"].includes(op?.kind) ? op.rotation : b.rotation,
      targetLayer=op?.kind === "place_on_layer" ? op.layer : b.layer;
    const rotationDelta=targetRotation-b.rotation;
    if (!close(c.x,targetX) || !close(c.y,targetY) || c.layer !== targetLayer || !close(c.rotation,targetRotation) ||
        c.locked !== b.locked || c.designator !== b.designator || !sameLibraryIdentity(c.device,b.device) ||
        !sameLibraryIdentity(c.footprint,b.footprint) || c.pads.length !== b.pads.length)
      throw new Error("Component readback mismatch");
    const sideChanged=op?.kind==="place_on_layer"&&op.layer!==b.layer;
    const [xmin,ymin,xmax,ymax]=sideChanged?a.constraints.region:[-Infinity,-Infinity,Infinity,Infinity];
    const maxPadRadius=Math.max(0,...b.pads.map(p=>Math.hypot(p.x-b.x,p.y-b.y)));
    if(sideChanged)placementDiagnostics={pad_count:c.pads.length,max_pad_radius_before:maxPadRadius,
      max_pad_radius_after:Math.max(0,...c.pads.map(p=>Math.hypot(p.x-targetX,p.y-targetY))),
      pads_outside_region:c.pads.filter(p=>p.x<xmin||p.x>xmax||p.y<ymin||p.y>ymax).length,
      pad_layer_mismatches:c.pads.filter(p=>{const old=b.pads.find(q=>q.id===p.id);return !old||p.layer!==(old.layer===b.layer?targetLayer:old.layer);}).length};
    if(placementProfile&&!padPositionsMatch(op.expected_pad_positions,c.pads))
      throw new Error("Physical Pad coordinates differ from the source-footprint pose and coordinate frame");
    for(const p of c.pads){
      const old=b.pads.find(q=>q.id===p.id);
      const expectedPadLayer=old?.layer===b.layer?targetLayer:old?.layer;
      if (!old || p.net !== old.net || p.number !== old.number || p.layer !== expectedPadLayer)
        throw new Error("Physical pad identity or side readback mismatch");
      if(placementProfile&&!sameNativePadGeometry(p,old))
        throw new Error("Native physical Pad shape, hole, or metallization changed during placement");
      if(sideChanged){
        if(!Number.isFinite(p.x)||!Number.isFinite(p.y)||p.x<xmin||p.x>xmax||p.y<ymin||p.y>ymax||
            Math.hypot(p.x-targetX,p.y-targetY)>maxPadRadius+0.15)
          throw new Error("Flipped physical pad lies outside the planned region or component envelope");
      }else{
        const rotated=rotationDelta ? api.sys_Math.rotate([{x:old.x,y:old.y}],rotationDelta,b.x,b.y)[0] : {x:old.x,y:old.y};
        const expectedX=rotated.x+targetX-b.x,expectedY=rotated.y+targetY-b.y;
        if (!closePhysicalPad(p.x,expectedX) || !closePhysicalPad(p.y,expectedY)) {
          padTransformDiagnostic={pad_number:p.number,
            expected_translation:{x:targetX-b.x,y:targetY-b.y},
            observed_translation:{x:p.x-old.x,y:p.y-old.y},
            error_distance:Math.hypot(p.x-expectedX,p.y-expectedY)};
          throw new Error("Physical pad transform mismatch");
        }
      }
    }
  }
  if (JSON.stringify([...after.nets].sort()) !== JSON.stringify([...baseline.nets].sort()) || JSON.stringify(after.layers) !== JSON.stringify(baseline.layers))
    throw new Error("Nets or layers changed");
  if (placementProfile && JSON.stringify(after.visual_geometry)!==JSON.stringify(baseline.visual_geometry))
    throw new Error("Placement candidate changed the pre-existing track/via/pour/outline inventory");
  const outlineOperation=a.operations.find(operation=>operation.kind==="outline"||operation.kind==="replace_outline");
  if(outlineOperation){
    if(after.outline_primitive_ids===null)throw new Error("Board outline inventory is unavailable after the edit");
    if(outlineOperation.kind==="outline"){
      const createdOutline=created.find(item=>item.op===outlineOperation);
      if(after.outline_primitive_ids.length!==1||!createdOutline||
          !after.outline_primitive_ids.includes(createdOutline.id)||baseline.outline_primitive_ids.length!==0)
        throw new Error("New board outline readback identity differs");
    }else if(after.outline_primitive_ids.length!==baseline.outline_primitive_ids.length||
        JSON.stringify(after.outline_primitive_ids)!==JSON.stringify(baseline.outline_primitive_ids)){
      throw new Error("Replaced board outline changed its primitive identity or count");
    }
  }
  for (const {op,id,polygon_source,resolved_library_uuid} of created) {
    await guard();
    const group=op.kind === "line" ? "pcb_PrimitiveLine" : op.kind === "via" ? "pcb_PrimitiveVia" : ["outline","replace_outline"].includes(op.kind) ? "pcb_PrimitivePolyline" : "pcb_PrimitiveComponent";
    const obj = await api[group].get(id);
    await guard();
    if (op.kind === "outline" || op.kind==="replace_outline") {
      const polygon=state(obj,"Polygon");
      const actualPolygon=polygon?.getSource?.()??null;
      if (state(obj,"Layer")!==11 || !close(state(obj,"LineWidth"),op.width) ||
          !sameClosedPolygon(polygon_source,actualPolygon))
        throw new Error("Board outline readback mismatch " + JSON.stringify({
          layer:state(obj,"Layer"),line_width:state(obj,"LineWidth"),
          expected_line_width:op.width,expected_length:polygon_source.length,
          actual_type:typeof actualPolygon,actual_length:Array.isArray(actualPolygon)?actualPolygon.length:null,
          actual_start:Array.isArray(actualPolygon)?actualPolygon.slice(0,6):actualPolygon,
          actual_end:Array.isArray(actualPolygon)?actualPolygon.slice(-6):null
        }));
    } else if(op.kind==="footprint"){
      const actual=state(obj,"Footprint");
      if(state(obj,"Designator")!==op.designator||actual?.uuid!==op.footprint_uuid||actual?.libraryUuid!==resolved_library_uuid)
        throw new Error("Visual-only footprint entity readback mismatch");
    } else if (state(obj,"Net") !== op.net) throw new Error("Created primitive net mismatch");
    if (op.kind === "line") {
      if (state(obj,"Layer") !== op.layer || !close(state(obj,"StartX"),op.x1) || !close(state(obj,"StartY"),op.y1) ||
          !close(state(obj,"EndX"),op.x2) || !close(state(obj,"EndY"),op.y2) || !close(state(obj,"LineWidth"),op.width))
        throw new Error("Line readback differs (automatic splitting requires a new plan)");
    } else if (op.kind === "via" && (!close(state(obj,"X"),op.x) || !close(state(obj,"Y"),op.y) || !close(state(obj,"HoleDiameter"),op.hole) ||
        !close(state(obj,"Diameter"),op.diameter) || state(obj,"ViaType") !== 0)) throw new Error("Via readback mismatch");
  }
  stage="commit";
  await guard();
  if (!await api.pcb_Document.commitCommandGroup(groupId)) throw new Error("Command group commit not confirmed");
  committed = true;
  const finalSource = await source();
  if (placementProfile) {
    stage="save-native-project";
    const currentProject=await api.dmt_Project.getCurrentProjectInfo();
    const currentDocument=await api.dmt_SelectControl.getCurrentDocumentInfo();
    if(currentProject?.uuid!==a.expected_project_uuid||currentDocument?.uuid!==a.pcb_uuid||
        currentDocument?.parentProjectUuid!==a.expected_project_uuid||currentDocument?.documentType!==3)
      return fail("save_unconfirmed","Placement committed but the exact project/PCB focus changed before save",
        {committed:true,recovery_required:true,source_sha256:await hash(finalSource),saved_to_native_project:false});
    const saved=await api.pcb_Document.save();
    if(saved!==true)
      return fail("save_unconfirmed","Placement committed but native project save was not confirmed",
        {committed:true,recovery_required:true,source_sha256:await hash(finalSource),saved_to_native_project:false});
    if(await api.dmt_Project.waitForReady(a.expected_project_uuid,30000)!==true)
      return fail("save_unconfirmed","Placement committed but project readiness after save was not confirmed",
        {committed:true,recovery_required:true,source_sha256:await hash(finalSource),saved_to_native_project:false});
    await new Promise(resolve=>setTimeout(resolve,1200));
    await guard();
    const savedSource=await source();
    if(semanticPcbHead(savedSource,a.pcb_uuid)!==semanticPcbHead(finalSource,a.pcb_uuid))
      return fail("save_unconfirmed","Native PCB semantic source changed while placement was saved",
        {committed:true,recovery_required:true,source_sha256:await hash(savedSource),saved_to_native_project:null});
    const savedSnapshot=await capture();
    if(savedSnapshot.source_sha256!==await hash(savedSource)||savedSnapshot.components.length!==baseline.components.length)
      return fail("save_unconfirmed","Saved placement source and complete component readback do not agree",
        {committed:true,recovery_required:true,source_sha256:await hash(savedSource),saved_to_native_project:null});
    for(const component of savedSnapshot.components){
      const previous=beforeComponents.get(component.id);
      const previousPads=new Map(previous?.pads.map(pad=>[pad.id,pad]));
      if(component.pads.length!==previousPads.size||component.pads.some(pad=>{
        const original=previousPads.get(pad.id);
        return !original||!sameNativePadGeometry(pad,original);
      }))
        return fail("save_unconfirmed","Native physical Pad shape, hole, or metallization changed while saving",
          {committed:true,recovery_required:true,source_sha256:savedSnapshot.source_sha256,saved_to_native_project:null});
    }
    const placementReadback=savedSnapshot.components.map(component=>({
    id:component.id,designator:component.designator,device_uuid:component.device?.uuid??null,
      device_library_uuid:component.device?.libraryUuid??null,
      footprint_uuid:component.footprint?.uuid??null,footprint_library_uuid:component.footprint?.libraryUuid??null,
      x:component.x,y:component.y,
      rotation:component.rotation,layer:component.layer,locked:component.locked,
      pads:component.pads.map(pad=>({id:pad.id,number:pad.number,net:pad.net,layer:pad.layer,x:pad.x,y:pad.y,
        pad_shape:pad.pad_shape,hole:pad.hole,metallization:pad.metallization}))
        .sort((left,right)=>left.id.localeCompare(right.id))
    })).sort((left,right)=>left.id.localeCompare(right.id));
    return {ok:true,status:"completed",group_id:groupId,operation_count:a.operations.length,
      candidate_id:a.placement_candidate_id,created_ids:[],source:savedSource,source_sha256:await hash(savedSource),
      semantic_source_sha256:savedSnapshot.semantic_source_sha256,
      saved_to_native_project:true,drc_required:true,atomic_placement_candidate:true,
      placement_readback:placementReadback,
      limitation:"Placement was saved after exact component/pad readback. Independent project reopen, DRC, routing, SI/PI, DFM and functional checks remain separate."};
  }
  return {ok:true,status:"completed",group_id:groupId,operation_count:a.operations.length,created_ids:created.map(x=>x.id),
    source:finalSource,source_sha256:await hash(finalSource),saved_to_native_project:false,drc_required:true,
    visual_only_component_count:visualFootprints.length,visual_only_no_device_or_net_binding:visualFootprints.length>0,
    limitation:"Footprint-only visual prototypes do not inherit schematic device or net binding. No collision/keepout proof, DRC, routing completeness, SI/PI, DFM or functional pass; do not fabricate until engineering verification."};
} catch (e) {
  let rollback = "not_needed";
  if (groupId && !committed) {
    try {
      await guard();
      if (!await api.pcb_Document.rollbackCommandGroup(groupId)) throw new Error("Rollback false");
      rollback = await hash(await source()) === baseline?.source_sha256 ? "source_verified" : "unverified";
    } catch (_) { rollback = "unverified"; }
  } else if (committed) rollback = "not_attempted_after_commit";
  const errorMessage=errorDetail(e);
  return fail("rejected",errorMessage,{stage,error_type:e?.name??typeof e,rollback,
    recovery_required:rollback !== "not_needed" && rollback !== "source_verified",committed,
    ...(placementDiagnostics?{placement_diagnostics:placementDiagnostics}:{}),
    ...(padTransformDiagnostic?{pad_transform_diagnostic:padTransformDiagnostic}:{})});
}
