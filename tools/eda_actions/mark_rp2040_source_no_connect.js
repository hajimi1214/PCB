// Apply the one source-verified KiCad No-Connect lost by the EPRJ3 importer.
// This reviewed action is intentionally limited to the RP2040 challenge J1 pin 4.
const a = __CLI__.args || {};
const api = typeof eda === "undefined" ? null : eda;
const SOURCE_SHA256 = "b72204fe19d41573968c9c9178403c5ad20262923d339846dd24dffdd6306c25";
let writeStarted = false;
const fail = (status, reason, extra = {}) => ({
  ok: false,
  status,
  reason,
  write_started: writeStarted,
  retry_allowed: !writeStarted,
  ...extra,
});
const has = (group, method) => typeof api?.[group]?.[method] === "function";
const read = (object, method) => {
  if (typeof object?.[method] !== "function") throw new Error(`UNSUPPORTED_GETTER:${method}`);
  return object[method]();
};
const hash = async value => {
  const bytes = typeof value === "string" ? new TextEncoder().encode(value) : value;
  const result = await globalThis.crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(result), byte => byte.toString(16).padStart(2, "0")).join("");
};
const compareText = (left, right) => left < right ? -1 : left > right ? 1 : 0;
const stableSource = (source, pageUuid) => {
  if (typeof source !== "string" || new TextEncoder().encode(source).length > 32 * 1024 * 1024)
    throw new Error("Schematic page source is absent or exceeds 32 MiB");
  const newline = source.indexOf("\n");
  const firstLine = source.slice(0, newline < 0 ? source.length : newline).replace(/\r$/, "");
  const split = firstLine.indexOf("||");
  if (split < 0) throw new Error("Schematic page DOCHEAD delimiter is missing");
  const shell = JSON.parse(firstLine.slice(0, split));
  const body = JSON.parse(firstLine.slice(split + 2).replace(/\|$/, ""));
  if (shell?.type !== "DOCHEAD" || body?.uuid !== pageUuid)
    throw new Error("Schematic page source identity differs from the requested page");
  delete body.client;
  delete body.updateTime;
  delete body.version;
  return `${JSON.stringify(shell)}||${JSON.stringify(body)}|${newline < 0 ? "" : source.slice(newline)}`;
};
const nativeSignature = async (projectUuid, netlist) => {
  if (netlist?.projectId !== projectUuid || !netlist.components || typeof netlist.components !== "object")
    throw new Error("Native schematic netlist project identity differs");
  const components = [];
  let pinCount = 0;
  for (const [key, component] of Object.entries(netlist.components)) {
    const props = component?.props;
    const pinMap = component?.pinInfoMap;
    if (!props || typeof props !== "object" || !pinMap || typeof pinMap !== "object")
      throw new Error("Native schematic component or pin map is malformed");
    const pins = Object.entries(pinMap).map(([pinKey, pin]) => {
      if (!pin || typeof pin !== "object") throw new Error("Native schematic pin record is malformed");
      const number = typeof pin.number === "string" && pin.number ? pin.number : String(pinKey);
      return [number, typeof pin.name === "string" ? pin.name : null,
        typeof pin.net === "string" && pin.net ? pin.net : null,
        typeof pin.pinClass === "string" ? pin.pinClass : null,
        typeof pin.pinDifferentialPairClass === "string" ? pin.pinDifferentialPairClass : null];
    });
    pins.sort((left, right) => compareText(JSON.stringify(left), JSON.stringify(right)));
    pinCount += pins.length;
    components.push([key, props.Designator, props["Unique ID"], props.Device, props.Footprint,
      props["Convert to PCB"], pins]);
  }
  components.sort((left, right) => compareText(JSON.stringify(left), JSON.stringify(right)));
  return {
    project_uuid: projectUuid,
    component_count: components.length,
    pin_count: pinCount,
    sha256: await hash(JSON.stringify({ project_uuid: projectUuid, components })),
  };
};
const captureNetlist = async (projectUuid, pageUuid) => {
  const file = await api.sch_ManufactureData.getNetlistFile(undefined, "JLCEDA");
  if (!file || typeof file.arrayBuffer !== "function" || !Number.isInteger(file.size) ||
      file.size <= 0 || file.size > 4 * 1024 * 1024)
    throw new Error("Native schematic netlist is absent or exceeds 4 MiB");
  const bytes = await file.arrayBuffer();
  if (!(bytes instanceof ArrayBuffer) || bytes.byteLength !== file.size)
    throw new Error("Native schematic netlist byte length differs from its File metadata");
  const netlist = JSON.parse(new TextDecoder().decode(bytes));
  const signature = await nativeSignature(projectUuid, netlist);
  if (signature.component_count !== 37 || signature.pin_count !== 202)
    throw new Error("Native schematic inventory differs from the source-registered 37-component/202-pin challenge");
  const matches = Object.values(netlist.components).filter(component =>
    component?.props?.Designator === "J1" && component?.props?.["Unique ID"] === "J1");
  if (matches.length !== 1) throw new Error("Native schematic does not contain one exact J1 component");
  const pin = matches[0].pinInfoMap?.["4"];
  if (!pin || (typeof pin.number === "string" && pin.number !== "4") ||
      (typeof pin.net === "string" && pin.net !== ""))
    throw new Error("J1 pin 4 must be present and unconnected in the native schematic netlist");
  return { netlist, signature, bytes, sha256: await hash(bytes) };
};
const exactFocus = async (projectUuid, pageUuid) => {
  const project = await api.dmt_Project.getCurrentProjectInfo();
  const focus = await api.dmt_SelectControl.getCurrentDocumentInfo();
  return project?.uuid === projectUuid && focus?.uuid === pageUuid &&
    focus?.parentProjectUuid === projectUuid && focus?.documentType === 1;
};
try {
  const requiredStrings = ["expected_project_uuid", "board_name", "pcb_uuid", "schematic_uuid",
    "page_uuid", "source_sha256", "attempt_id"];
  if (requiredStrings.some(key => typeof a[key] !== "string" || !a[key]))
    return fail("rejected", "Exact project, Board, PCB, schematic, page, source and attempt identities are required");
  if (a.source_sha256 !== SOURCE_SHA256 || !/^[0-9a-f]{32}$/i.test(a.attempt_id) ||
      !/^[0-9a-f]{8,64}$/i.test(a.expected_project_uuid) || !/^[0-9a-f]{8,64}$/i.test(a.pcb_uuid) ||
      !/^[0-9a-f]{8,64}$/i.test(a.schematic_uuid) || !/^[0-9a-f]{8,64}$/i.test(a.page_uuid))
    return fail("rejected", "Only the exact source-registered RP2040 J1 pin 4 marker is supported");
  for (const [group, method] of [["dmt_Project", "getCurrentProjectInfo"],
    ["dmt_Board", "getAllBoardsInfo"], ["dmt_SelectControl", "getCurrentDocumentInfo"],
    ["dmt_EditorControl", "openDocument"], ["dmt_EditorControl", "activateDocument"],
    ["dmt_EditorControl", "waitForDocumentReady"], ["sch_PrimitiveComponent", "getAll"],
    ["sch_ManufactureData", "getNetlistFile"], ["sys_FileManager", "getDocumentSource"],
    ["sch_Document", "save"]])
    if (!has(group, method)) return fail("unsupported", `${group}.${method} is absent`);

  const project = await api.dmt_Project.getCurrentProjectInfo();
  if (project?.uuid !== a.expected_project_uuid)
    return fail("target_mismatch", "Current project differs from the registered native working copy");
  const boards = await api.dmt_Board.getAllBoardsInfo();
  if (!Array.isArray(boards) || boards.length > 64)
    return fail("unsupported", "Project Board inventory is invalid or exceeds 64 entries");
  const matches = boards.filter(board => board?.parentProjectUuid === project.uuid &&
    board?.name === a.board_name && board?.pcb?.uuid === a.pcb_uuid &&
    board?.schematic?.uuid === a.schematic_uuid &&
    (board.schematic.page || []).some(page => page?.uuid === a.page_uuid));
  if (matches.length !== 1)
    return fail("target_mismatch", "Exact Board/PCB/schematic/page association is not unique");
  const tab = await api.dmt_EditorControl.openDocument(a.page_uuid);
  if (typeof tab !== "string" || !tab || await api.dmt_EditorControl.activateDocument(tab) !== true ||
      await api.dmt_EditorControl.waitForDocumentReady(tab, 30000) !== true ||
      !await exactFocus(project.uuid, a.page_uuid))
    return fail("unavailable", "Exact source-associated schematic page could not be focused");

  const sourceBefore = stableSource(await api.sys_FileManager.getDocumentSource(), a.page_uuid);
  const sourceBeforeSha256 = await hash(sourceBefore);
  const before = await captureNetlist(project.uuid, a.page_uuid);
  const components = await api.sch_PrimitiveComponent.getAll();
  if (!Array.isArray(components) || components.length > 2000)
    return fail("unsupported", "Schematic page component inventory is invalid or exceeds 2000 objects");
  const exactComponents = components.filter(component =>
    read(component, "getState_Designator") === "J1" && read(component, "getState_UniqueId") === "J1");
  if (exactComponents.length !== 1 || typeof exactComponents[0]?.getAllPins !== "function")
    return fail("target_mismatch", "The exact J1 schematic component or its pins are not uniquely available");
  const pins = await exactComponents[0].getAllPins();
  if (!Array.isArray(pins) || pins.length > 128)
    return fail("unsupported", "J1 pin inventory is invalid or exceeds 128 entries");
  const pinMatches = pins.filter(pin => read(pin, "getState_PinNumber") === "4");
  if (pinMatches.length !== 1)
    return fail("target_mismatch", "J1 pin number 4 is absent or duplicated on the exact schematic page");
  const targetPin = pinMatches[0];
  const primitiveId = read(targetPin, "getState_PrimitiveId");
  const currentNoConnect = read(targetPin, "getState_NoConnected");
  if (typeof primitiveId !== "string" || !primitiveId || typeof currentNoConnect !== "boolean")
    return fail("unsupported", "J1 pin 4 lacks stable identity or No-Connect state readback");
  if (currentNoConnect === true)
    return { ok: true, status: "already_marked", write_started: false, retry_allowed: false,
      attempt_id: a.attempt_id, source_sha256: SOURCE_SHA256, project_uuid: project.uuid,
      board_name: a.board_name, pcb_uuid: a.pcb_uuid, schematic_uuid: a.schematic_uuid,
      page_uuid: a.page_uuid, designator: "J1", pin_number: "4", pin_primitive_id: primitiveId,
      before_no_connected: true, after_no_connected: true, save_returned_true: null,
      source_page_sha256_before: sourceBeforeSha256, source_page_sha256_after: sourceBeforeSha256,
      native_netlist_sha256_before: before.sha256, native_netlist_sha256_after: before.sha256,
      connectivity_signature_sha256_before: before.signature.sha256,
      connectivity_signature_sha256_after: before.signature.sha256,
      schematic_component_count: before.signature.component_count, schematic_pin_count: before.signature.pin_count };
  if (!targetPin.toAsync || typeof targetPin.toAsync !== "function")
    return fail("unsupported", "J1 pin 4 does not expose the documented asynchronous setter wrapper");
  const asyncPin = targetPin.toAsync();
  if (typeof asyncPin?.setState_NoConnected !== "function" || typeof asyncPin.done !== "function")
    return fail("unsupported", "J1 pin 4 instance does not expose setState_NoConnected and done");

  writeStarted = true;
  asyncPin.setState_NoConnected(true);
  const committed = await asyncPin.done();
  if (!committed || read(committed, "getState_PrimitiveId") !== primitiveId)
    return fail("write_unverified", "The No-Connect setter did not commit to the exact J1 pin instance",
      { pin_primitive_id: primitiveId });
  if (!await exactFocus(project.uuid, a.page_uuid))
    return fail("target_mismatch", "Project or page focus changed after the No-Connect mutation",
      { pin_primitive_id: primitiveId });
  const saveReturnedTrue = await api.sch_Document.save();
  if (saveReturnedTrue !== true)
    return fail("save_failed", "Native schematic save did not return true", { pin_primitive_id: primitiveId });

  const finalComponents = await api.sch_PrimitiveComponent.getAll();
  const finalMatches = Array.isArray(finalComponents) ? finalComponents.filter(component =>
    read(component, "getState_Designator") === "J1" && read(component, "getState_UniqueId") === "J1") : [];
  if (finalMatches.length !== 1 || typeof finalMatches[0]?.getAllPins !== "function")
    return fail("readback_failed", "J1 component identity was not stable after save", { pin_primitive_id: primitiveId });
  const finalPins = await finalMatches[0].getAllPins();
  const finalPinMatches = Array.isArray(finalPins) ? finalPins.filter(pin =>
    read(pin, "getState_PinNumber") === "4" && read(pin, "getState_PrimitiveId") === primitiveId) : [];
  if (finalPinMatches.length !== 1 || read(finalPinMatches[0], "getState_NoConnected") !== true)
    return fail("readback_failed", "Saved J1 pin 4 No-Connect state did not read back true", { pin_primitive_id: primitiveId });

  const after = await captureNetlist(project.uuid, a.page_uuid);
  const sourceAfter = stableSource(await api.sys_FileManager.getDocumentSource(), a.page_uuid);
  if (!await exactFocus(project.uuid, a.page_uuid) || after.signature.sha256 !== before.signature.sha256 ||
      sourceAfter === sourceBefore)
    return fail("source_changed", "The saved No-Connect state did not preserve circuit connectivity or change the page source",
      { pin_primitive_id: primitiveId, before_connectivity_sha256: before.signature.sha256,
        after_connectivity_sha256: after.signature.sha256 });
  return { ok: true, status: "source_verified_no_connect_marked", write_started: true, retry_allowed: false,
    attempt_id: a.attempt_id, source_sha256: SOURCE_SHA256, project_uuid: project.uuid,
    board_name: a.board_name, pcb_uuid: a.pcb_uuid, schematic_uuid: a.schematic_uuid,
    page_uuid: a.page_uuid, designator: "J1", pin_number: "4", pin_primitive_id: primitiveId,
    before_no_connected: false, after_no_connected: true, save_returned_true: true,
    source_page_sha256_before: sourceBeforeSha256, source_page_sha256_after: await hash(sourceAfter),
    native_netlist_sha256_before: before.sha256, native_netlist_sha256_after: after.sha256,
    connectivity_signature_sha256_before: before.signature.sha256,
    connectivity_signature_sha256_after: after.signature.sha256,
    schematic_component_count: after.signature.component_count, schematic_pin_count: after.signature.pin_count,
    limitation: "Only the source-verified J1 pin 4 No-Connect state was changed. PCB geometry was not accessed or modified." };
} catch (error) {
  return fail(writeStarted ? "outcome_unknown" : "unavailable", String(error?.message ?? error));
}
