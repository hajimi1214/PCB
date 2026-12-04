// Export one-click Gerber, BOM and pick-and-place data from the exact focused PCB.
const fileDigest = async bytes => {
  const value = await globalThis.crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(value), b => b.toString(16).padStart(2,"0")).join("");
};
const exported = [];
const verifyCopperFills = async () => {
  if (typeof api?.pcb_PrimitivePour?.getAll !== "function")
    throw new Error("Native copper-pour inventory is unavailable");
  const pours = await api.pcb_PrimitivePour.getAll();
  await guard();
  if (!Array.isArray(pours) || pours.length > 10000)
    throw new Error("Native copper-pour inventory is invalid or exceeds the local limit");
  const rows = [];
  for (const pour of pours) {
    if (typeof pour?.getState_PrimitiveId !== "function" ||
        typeof pour?.getState_Layer !== "function" ||
        typeof pour?.getState_Net !== "function" ||
        typeof pour?.getCopperRegion !== "function")
      throw new Error("Copper-pour identity or fill-readback API is incomplete");
    const identity = {primitive_id:pour.getState_PrimitiveId(),layer:pour.getState_Layer(),net:pour.getState_Net()};
    const region = await pour.getCopperRegion();
    await guard();
    if (!region || typeof region.getState_PourPrimitiveId !== "function" ||
        typeof region.getState_PourFills !== "function" || region.getState_PourPrimitiveId() !== identity.primitive_id)
      throw new Error("Copper-pour fill is absent or linked to a different outline");
    const fills = region.getState_PourFills();
    if (!Array.isArray(fills) || fills.length === 0 || fills.some(fill => fill?.fill !== true))
      throw new Error("Copper-pour contains an empty, unresolved or unfilled region");
    rows.push({...identity,name:typeof pour.getState_PourName === "function" ? pour.getState_PourName() : null,
      poured_object_present:true,fill_readback_supported:true,
      current_fill_count:fills.length,currently_filled_count:fills.length,unknown_fill_count:0});
  }
  rows.sort((left,right) => left.primitive_id.localeCompare(right.primitive_id));
  return rows;
};
let sourceShaBefore = null;
let sourceShaAfter = null;
let nonPourSourceSha = null;
let nonPourSourceShaAfter = null;
let copperStateBefore = null;
let copperStateAfter = null;
const verifyDesignRecords = async () => {
  const currentSource = await source();
  nonPourSourceShaAfter = await nonPourSourceHash(currentSource);
  if (nonPourSourceShaAfter !== nonPourSourceSha)
    throw new Error("A PCB design record other than derived copper fill changed during manufacturing export");
  sourceShaAfter = await semanticSourceHash(currentSource);
};
try {
  if (!/^[0-9a-f]{64}$/.test(a.expected_source_sha256 || ""))
    return fail("rejected","A verified PCB source digest is required");
  if (typeof a.artifact_directory !== "string" || a.artifact_directory.length > 512)
    return fail("rejected","A managed manufacturing output directory is required");
  const folder = a.artifact_directory.replace(/[\\/]+$/, "").split(/[\\/]/).pop();
  if (!/^pcb-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{16}$/.test(folder || ""))
    return fail("rejected","Manufacturing output directory identity is invalid");
  for (const [group,method] of [
    ["pcb_ManufactureData","getGerberFile"],
    ["pcb_ManufactureData","getBomFile"],
    ["pcb_ManufactureData","getPickAndPlaceFile"],
    ["sys_FileSystem","saveFileToFileSystem"]
  ]) if (typeof api?.[group]?.[method] !== "function")
    return fail("unsupported",`${group}.${method} is absent`);
  const initialSource = await source();
  sourceShaBefore = await semanticSourceHash(initialSource);
  nonPourSourceSha = await nonPourSourceHash(initialSource);
  if (sourceShaBefore !== a.expected_source_sha256)
    return fail("rejected","PCB changed before manufacturing export");
  copperStateBefore = await verifyCopperFills();

  const basename = folder;
  const outputs = [
    {kind:"gerber",name:"Gerber.zip",create:()=>api.pcb_ManufactureData.getGerberFile(`${basename}_Gerber`)},
    {kind:"bom",name:"BOM.xlsx",create:()=>api.pcb_ManufactureData.getBomFile(`${basename}_BOM`,"xlsx")},
    {kind:"pick_and_place",name:"PickAndPlace.tsv",create:()=>api.pcb_ManufactureData.getPickAndPlaceFile(`${basename}_PickAndPlace`,"csv","mm")}
  ];
  for (const output of outputs) {
    await guard();
    const file = await output.create();
    await guard();
    if (!file || !Number.isInteger(file.size) || file.size <= 0 || file.size > 80*1024*1024 || typeof file.arrayBuffer !== "function")
      throw new Error(`${output.kind} file is absent, unreadable, or exceeds 80 MiB`);
    const bytes = await file.arrayBuffer();
    if (!(bytes instanceof ArrayBuffer) || bytes.byteLength !== file.size)
      throw new Error(`${output.kind} byte length is inconsistent`);
    const afterGeneration = await source();
    nonPourSourceShaAfter = await nonPourSourceHash(afterGeneration);
    if (nonPourSourceShaAfter !== nonPourSourceSha)
      throw new Error("A PCB design record other than derived copper fill changed while manufacturing data was generated");
    sourceShaAfter = await semanticSourceHash(afterGeneration);
    copperStateAfter = await verifyCopperFills();
    if (JSON.stringify(copperStateAfter) !== JSON.stringify(copperStateBefore))
      throw new Error("Copper-pour identity or fill inventory changed during manufacturing export");
    const path = `${a.artifact_directory.replace(/[\\/]+$/, "")}\\${output.name}`;
    if (await api.sys_FileSystem.saveFileToFileSystem(path,file) !== true)
      throw new Error(`${output.kind} file save was not confirmed`);
    exported.push({kind:output.kind,name:output.name,bytes:file.size,sha256:await fileDigest(bytes)});
    await guard();
    await verifyDesignRecords();
    copperStateAfter = await verifyCopperFills();
    if (JSON.stringify(copperStateAfter) !== JSON.stringify(copperStateBefore))
      throw new Error("Copper-pour identity or fill inventory changed during manufacturing export");
  }
  return {ok:true,status:"completed",pcb_uuid:a.pcb_uuid,project_uuid:a.expected_project_uuid,
    source_sha256:a.expected_source_sha256,source_sha256_before:sourceShaBefore,source_sha256_after:sourceShaAfter,
    non_pour_source_sha256_before:nonPourSourceSha,non_pour_source_sha256_after:nonPourSourceShaAfter,
    design_records_stable:nonPourSourceSha===nonPourSourceShaAfter,
    copper_fill_snapshot_before:copperStateBefore,copper_fill_snapshot_after:copperStateAfter,
    derived_pour_source_changed:sourceShaBefore!==sourceShaAfter,
    gerber_profile:"JLCEDA one-click defaults",files:exported,
    manufacturing_acceptance:false,independent_cam_review_required:true};
} catch (e) {
  return fail(exported.length ? "partial" : "rejected",String(e.message),
    {files:exported,discard_output_directory:true});
}
