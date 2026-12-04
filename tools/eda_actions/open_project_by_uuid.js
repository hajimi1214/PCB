// Open one exact existing project in the explicitly selected session.
const args = __CLI__.args || {};
const api = typeof eda === "undefined" ? null : eda;
const has = (group, method) => typeof api?.[group]?.[method] === "function";
const fail = (status, reason) => ({ok: false, status, read_only: true, reason});

for (const [group, method] of [
  ["dmt_Project", "getCurrentProjectInfo"],
  ["dmt_Project", "openProject"],
  ["dmt_Project", "waitForReady"]
]) {
  if (!has(group, method)) return fail("unsupported", `${group}.${method} is absent.`);
}
if (typeof args.expected_project_uuid !== "string" || !args.expected_project_uuid)
  return fail("rejected", "An explicit project UUID is required.");

const current = await api.dmt_Project.getCurrentProjectInfo();
if (current?.uuid === args.expected_project_uuid)
  return {ok: true, status: "observed", read_only: true, already_open: true,
    project_uuid: current.uuid};
if (current?.uuid)
  return fail("target_mismatch", "The session already has a different project open.");

const opened = await api.dmt_Project.openProject(args.expected_project_uuid);
if (opened !== true) return fail("rejected", "EDA did not confirm opening the requested project.");
if (await api.dmt_Project.waitForReady(args.expected_project_uuid, 30000) !== true)
  return fail("unavailable", "The requested project did not become ready.");

const after = await api.dmt_Project.getCurrentProjectInfo();
if (after?.uuid !== args.expected_project_uuid)
  return fail("target_mismatch", "The selected project differs from the requested UUID.");
return {ok: true, status: "observed", read_only: true, already_open: false,
  project_uuid: after.uuid};
