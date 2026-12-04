// Fixed, read-only action body. CLI supplies __CLI__.args; no user source code.
const args = __CLI__.args || {};
const api = typeof eda === "undefined" ? null : eda;
if (!api) return {ok: false, status: "unsupported", reason: "EDA API is absent."};
const has = (group, method) => typeof api[group]?.[method] === "function";
const readBoolean = method => {
  if (!has("sys_Environment", method)) return null;
  try {
    const value = api.sys_Environment[method]();
    return typeof value === "boolean" ? value : null;
  } catch {
    return null;
  }
};
const readValue = async (group, method) => {
  if (!has(group, method)) return null;
  try {
    return await api[group][method]();
  } catch {
    return null;
  }
};
const capabilities = {};
for (const [group, methods] of Object.entries({
  sys_Environment: ["getEditorCurrentVersion", "isClient", "isJLCEDAProEdition", "isOnlineMode", "isHalfOfflineMode", "isOfflineMode", "getUserInfo"],
  lib_Device: ["get", "create", "delete"],
  lib_Footprint: ["get", "getDocumentSource"],
  lib_Symbol: ["get"],
  lib_LibrariesList: ["getSystemLibraryUuid", "getProjectLibraryUuid", "getPersonalLibraryUuid"],
  dmt_SelectControl: ["getCurrentDocumentInfo"],
  dmt_Project: ["getCurrentProjectInfo", "openProject", "waitForReady"],
  dmt_Team: ["getAllTeamsInfo"],
  dmt_Board: ["getAllBoardsInfo", "createBoard"],
  dmt_Schematic: ["getAllSchematicsInfo", "getSchematicInfo", "copySchematic"],
  dmt_EditorControl: ["openDocument", "activateDocument", "waitForDocumentReady"],
  pcb_PrimitiveComponent: ["getAll", "get", "modify", "create", "getAllPinsByPrimitiveId"],
  pcb_PrimitivePad: ["getAll", "getAllPrimitiveId", "get", "create"],
  sch_PrimitiveComponent: ["getAll", "get", "create", "modify", "getAllPinsByPrimitiveId"],
  sch_SourcePrimitiveComponent: ["get", "update", "replace"],
  sch_PrimitivePin: ["getAll", "get"],
  pcb_PrimitiveLine: ["getAll", "get", "create"],
  pcb_PrimitiveVia: ["getAll", "get", "create"],
  pcb_PrimitiveText: ["getAll", "get", "modify"],
  pcb_PrimitiveAttr: ["getAll", "get", "modify"],
  pcb_Layer: ["getAllLayers", "getTheNumberOfCopperLayers", "setTheNumberOfCopperLayers", "getStackup"],
  pcb_Net: ["getAllNets", "getAllNetsName"],
  sch_ManufactureData: ["getNetlistFile"],
  pcb_ManufactureData: ["getNetlistFile", "getGerberFile", "getBomFile", "getPickAndPlaceFile"],
  pcb_Drc: ["getDrcResult", "checkDetailed"],
  sys_FileManager: ["getDocumentSource", "getProjectFile", "importProjectByProjectFile", "getDeviceFileByDeviceUuid"],
  sys_FileSystem: ["saveFileToFileSystem", "readFileFromFileSystem"],
  sys_Math: ["rotate"],
  pcb_Document: ["beginCommandGroup", "commitCommandGroup", "rollbackCommandGroup", "save", "autoLayout", "startAutoLayout", "autoRouting", "startAutoRouting", "getAutoJobStatus", "cancelAutoJob", "getAutoJobLog", "getRatlines", "importChanges"],
  pcb_PrimitivePolyline: ["create", "get", "getAll"],
  pcb_PrimitivePour: ["getAll", "rebuildAllCopperRegions"],
  pcb_PrimitivePoured: ["getAll"],
  pcb_MathPolygon: ["createPolygon"],
  pcb_PrimitiveLine: ["create", "get"],
  pcb_PrimitiveVia: ["create", "get"]
})) for (const method of methods) capabilities[`${group}.${method}`] = has(group, method);
let current = null;
if (has("dmt_SelectControl", "getCurrentDocumentInfo"))
  current = await readValue("dmt_SelectControl", "getCurrentDocumentInfo");
if (args.expected_document_uuid && current?.uuid !== args.expected_document_uuid)
  return {ok: false, status: "target_mismatch", reason: "Focused document differs from the requested UUID."};
const teams = await readValue("dmt_Team", "getAllTeamsInfo");
const library_ids={
  system:await readValue("lib_LibrariesList","getSystemLibraryUuid"),
  project:await readValue("lib_LibrariesList","getProjectLibraryUuid"),
  personal:await readValue("lib_LibrariesList","getPersonalLibraryUuid")
};
const runtime_mode_values = {
  online: readBoolean("isOnlineMode"),
  half_offline: readBoolean("isHalfOfflineMode"),
  offline: readBoolean("isOfflineMode")
};
const known_mode_count = Object.values(runtime_mode_values).filter(value => typeof value === "boolean").length;
let user_info_available = null;
if (has("sys_Environment", "getUserInfo")) {
  const user = await readValue("sys_Environment", "getUserInfo");
  user_info_available = user === null || user === undefined ? null : !!user?.uuid;
}
return {
  ok: true, status: "observed", read_only: true,
  version: has("sys_Environment", "getEditorCurrentVersion") ? api.sys_Environment.getEditorCurrentVersion() : null,
  is_client: has("sys_Environment", "isClient") ? api.sys_Environment.isClient() : null,
  is_jlceda_pro: has("sys_Environment", "isJLCEDAProEdition") ? api.sys_Environment.isJLCEDAProEdition() : null,
  runtime_mode: {
    ...runtime_mode_values,
    status: known_mode_count === 3 ? "observed" : known_mode_count === 0 ? "unavailable" : "partial",
    user_info_available,
    team_count: Array.isArray(teams) ? teams.length : null,
    personal_team_count: Array.isArray(teams) ? teams.filter(team=>["personal","个人"].includes(String(team?.name??"").toLowerCase())).length : null
  },
  library_ids,
  current_document: current ? {uuid: current.uuid, document_type: current.documentType, project_uuid: current.parentProjectUuid} : null,
  runtime_primitives: {
    web_crypto_sha256: typeof globalThis.crypto?.subtle?.digest === "function",
    file_array_buffer: typeof File !== "undefined" && typeof File.prototype.arrayBuffer === "function"
  },
  capabilities,
  limitation: "Method presence is not a successful operation or a board verification."
};
