// Read only exact-keyword import diagnostics from the active EDA logger.
const args = __CLI__.args || {};
const api = typeof eda === "undefined" ? null : eda;
const fail = (status, reason) => ({ok:false,status,reason});
const searchTerms = [
  "rp2040-minimal-power-symbol-v1",
  "bf058480fdf24a9bbdf389068938dced",
  "3b14d09b65e3938d",
  "fc31f36a31460927",
  "rp2040-minimal-pro-symbol-compat-v1.zip",
  "rp2040-minimal-pro-global-label-compat-v2.zip",
  "rp2040-minimal-pro-global-label-compat-v3.zip",
  "rp2040-g1-public-v3-20261129",
  "RPI-RP2040-MINIMAL_R3-S1.kicad_sch",
  "RPI-RP2040-MINIMAL_R3-S1_1",
  "importChanges",
  "schematic import",
  "import changes",
  "lib_Device.create",
  "G1_SOURCE_U3"
];
const redact = message => String(message)
  .replace(/\b(?:access[_-]?token|api[_-]?key|authorization)\s*[:=]\s*[^\s,;]+/gi,"[credential redacted]")
  .replace(/(?:[A-Za-z]:\\|\\\\)[^\s"<>]+/g,"[path redacted]")
  .replace(/\b[0-9a-f]{32,64}\b/gi,"[identifier redacted]")
  .slice(0,500);

try {
  if (Object.keys(args).length !== 0)
    return fail("rejected","Import diagnostic capture accepts no caller-supplied search terms");
  if (typeof api?.sys_Log?.find !== "function")
    return fail("unsupported","sys_Log.find is unavailable in this EDA session");

  const found = new Map();
  for (const term of searchTerms) {
    const rows = await api.sys_Log.find(term);
    if (!Array.isArray(rows) || rows.length > 500)
      return fail("unsupported","EDA log search returned an invalid or oversized result");
    for (const row of rows) {
      if (!row || typeof row.timestamp !== "number" ||
          typeof row.type !== "string" || typeof row.message !== "string")
        return fail("unsupported","EDA log search returned a malformed entry");
      if (!row.message.toLowerCase().includes(term.toLowerCase())) continue;
      const entry = {
        timestamp: row.timestamp,
        type: row.type,
        message: redact(row.message)
      };
      found.set(JSON.stringify(entry),entry);
    }
  }

  const entries = [...found.values()]
    .sort((left,right) => left.timestamp-right.timestamp)
    .slice(-25);
  return {
    ok:true,
    status:"observed",
    read_only:true,
    search_terms:searchTerms,
    matching_entry_count:found.size,
    entries,
    limitations:[
      "Only exact fixed search terms were queried.",
      "No match does not prove the importer emitted no diagnostic.",
      "Paths and identifier-shaped values are redacted from returned messages."
    ]
  };
} catch (error) {
  return fail("unavailable",String(error?.message ?? error));
}
