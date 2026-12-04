// Import one registered KiCad challenge archive into an isolated local EPRJ3 project.
const args = __CLI__.args || {};
const api = typeof eda === "undefined" ? null : eda;
const fail = (status, reason, extra = {}) => ({ok: false, status, reason, ...extra});
const has = (group, method) => typeof api?.[group]?.[method] === "function";
const expectedSourceSha256 = "a49c3ab0da454da47ebed2c734300f9ea2842bc99baf99967485f60f3f8be83c";
const expectedSourceSuffix = "/local/board-challenges/sources/rp2040-minimal-pro-global-label-compat-v3.zip";
const expectedOutputSuffix = `/local/board-challenges/native-projects/${expectedSourceSha256}`;
const normalize = value => String(value || "").replace(/\\/g, "/").replace(/\/+$/g, "");
const isAbsolutePath = value => /^[A-Za-z]:\//.test(value) || value.startsWith("/");
const hasUnsafePathSegment = value => value.split("/").some(part => part === "." || part === "..");
const isSha256 = value => typeof value === "string" && /^[0-9a-f]{64}$/.test(value);
let submissionStarted = false;
let projectUuid = null;

try {
  for (const [group, method] of [
    ["sys_Environment", "isClient"],
    ["sys_Environment", "isJLCEDAProEdition"],
    ["sys_Environment", "isOnlineMode"],
    ["sys_Environment", "isHalfOfflineMode"],
    ["sys_Environment", "isOfflineMode"],
    ["dmt_Project", "getCurrentProjectInfo"],
    ["dmt_Project", "openProject"],
    ["dmt_Project", "waitForReady"],
    ["dmt_Board", "getAllBoardsInfo"],
    ["sys_FileSystem", "readFileFromFileSystem"],
    ["sys_FileManager", "importProjectByProjectFile"],
  ]) {
    if (!has(group, method)) return fail("unsupported", `${group}.${method} is absent.`);
  }

  if (api.sys_Environment.isClient() !== true || api.sys_Environment.isJLCEDAProEdition() !== true)
    return fail("unsupported", "Local KiCad conversion requires the JLCEDA Pro desktop client.");

  const online = api.sys_Environment.isOnlineMode();
  const halfOffline = api.sys_Environment.isHalfOfflineMode();
  const offline = api.sys_Environment.isOfflineMode();
  if (online === true || !(halfOffline === true || offline === true))
    return fail("precondition_failed_no_project_created",
      "Local KiCad-to-EPRJ3 conversion requires JLCEDA half-offline or offline mode.",
      {retry_allowed: true, project_created: false, archive_read: false});

  if (args.expected_source_sha256 !== expectedSourceSha256 || !isSha256(args.expected_source_sha256))
    return fail("rejected", "Only the registered RP2040 Pro-compatible KiCad archive hash is accepted.");

  const sourcePath = normalize(args.source_path);
  const projectDirectory = normalize(args.project_directory);
  const localMarker = "/local/board-challenges/sources/";
  const markerIndex = sourcePath.lastIndexOf(localMarker);
  if (!isAbsolutePath(sourcePath) || !isAbsolutePath(projectDirectory) ||
      hasUnsafePathSegment(sourcePath) || hasUnsafePathSegment(projectDirectory) ||
      markerIndex < 0 || !sourcePath.endsWith(expectedSourceSuffix))
    return fail("rejected", "The registered RP2040 KiCad archive must use its repository-local source path.");

  const repositoryRoot = sourcePath.slice(0, markerIndex);
  if (projectDirectory !== `${repositoryRoot}${expectedOutputSuffix}`)
    return fail("rejected", "The EPRJ3 output directory must be the exact hash-named isolated destination.");

  const currentProject = await api.dmt_Project.getCurrentProjectInfo();
  if (currentProject?.uuid)
    return fail("target_mismatch", "Local KiCad conversion requires a blank EDA session.");

  const file = await api.sys_FileSystem.readFileFromFileSystem(sourcePath);
  if (!file || typeof file.arrayBuffer !== "function" || !Number.isFinite(file.size) ||
      file.size <= 0 || file.size > 100 * 1024 * 1024)
    return fail("unavailable", "The registered local KiCad ZIP is absent or exceeds the 100 MiB limit.");

  const bytes = await file.arrayBuffer();
  if (!(bytes instanceof ArrayBuffer) || bytes.byteLength !== file.size)
    return fail("unavailable", "The KiCad ZIP byte count is inconsistent.");
  if (!globalThis.crypto?.subtle?.digest)
    return fail("unsupported", "Web Crypto SHA-256 is unavailable in this Pro runtime.");

  const digest = await globalThis.crypto.subtle.digest("SHA-256", bytes);
  const sourceSha256 = Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, "0")).join("");
  if (sourceSha256 !== expectedSourceSha256)
    return fail("target_mismatch", "The local KiCad ZIP bytes differ from the registered archive hash.");

  submissionStarted = true;
  const imported = await api.sys_FileManager.importProjectByProjectFile(
    file,
    "KiCad",
    {associateFootprint: true, associate3DModel: false},
    {operation: "Offline Client Local Path", folderPath: projectDirectory, fileFormat: "EPRJ3"},
  );
  if (typeof imported?.uuid !== "string" || !imported.uuid)
    return fail("outcome_unknown", "EDA returned no local project UUID after KiCad import submission.",
      {outcome_unknown: true, project_created: null, source_project_may_exist: true,
        retry_allowed: false, source_sha256: sourceSha256});

  projectUuid = imported.uuid;
  if (api.sys_Environment.isOnlineMode() === true)
    return fail("partial", "EDA mode changed during local KiCad import; inspect the exact local project.",
      {project_uuid: projectUuid, project_created: true, source_sha256: sourceSha256});
  if (await api.dmt_Project.openProject(projectUuid) !== true ||
      await api.dmt_Project.waitForReady(projectUuid, 60000) !== true)
    return fail("partial", "The local KiCad project was created but could not be opened for verification.",
      {project_uuid: projectUuid, project_created: true, source_sha256: sourceSha256,
        project_directory: projectDirectory});

  const projectAfter = await api.dmt_Project.getCurrentProjectInfo();
  const boards = await api.dmt_Board.getAllBoardsInfo();
  if (projectAfter?.uuid !== projectUuid || !Array.isArray(boards) || boards.length === 0 || boards.length > 64 ||
      boards.some(board => board?.parentProjectUuid !== projectUuid || !board?.pcb?.uuid || !board?.schematic?.uuid))
    return fail("partial", "The local EPRJ3 project lacks complete exact Board/PCB/schematic associations.",
      {project_uuid: projectUuid, project_created: true, source_sha256: sourceSha256,
        project_directory: projectDirectory, board_count: Array.isArray(boards) ? boards.length : null});

  return {
    ok: true,
    status: "local_kicad_project_imported",
    local_only: true,
    cloud_upload: false,
    source_id: "case-rp2040-pro-compatible-kicad-archive",
    source_sha256: sourceSha256,
    project_uuid: projectUuid,
    project_directory: projectDirectory,
    file_format: "EPRJ3",
    boards: boards.map(board => ({
      board_name: board.name,
      pcb_uuid: board.pcb.uuid,
      schematic_uuid: board.schematic.uuid,
      schematic_page_count: Array.isArray(board.schematic.page) ? board.schematic.page.length : null,
    })),
    import_options: {associate_footprint: true, associate_3d_model: false},
    limitation: "Local project and Board associations are verified; source declaration parity, Device/Footprint/Pin-to-Pad mapping and native-save persistence require separate checks.",
  };
} catch (error) {
  const reason = String(error?.message ?? error);
  if (submissionStarted)
    return fail("outcome_unknown", reason.slice(0, 400),
      {outcome_unknown: true, project_created: projectUuid ? true : null,
        source_project_may_exist: true, retry_allowed: false, project_uuid: projectUuid});
  return fail("rejected", reason.slice(0, 400), {retry_allowed: true, project_created: false});
}
