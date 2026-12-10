/**
 * JSON lines, so a launchd log is greppable without a parser.
 *
 * Deliberately duplicated from `herald` rather than shared, as `herald` duplicates `steward`'s. `contracts` is the only thing both
 * services import, and it is the enforced seam between them — putting a logger there would make it
 * a general-purpose shared library, which is how the two ends stop being independently deployable.
 * Fifteen lines is a cheaper price than that.
 */
type Fields = Record<string, unknown>;

function emit(level: string, event: string, fields: Fields): void {
  console.log(JSON.stringify({ at: new Date().toISOString(), level, event, ...fields }));
}

export const log = {
  info: (event: string, fields: Fields = {}): void => {
    emit("info", event, fields);
  },
  warn: (event: string, fields: Fields = {}): void => {
    emit("warn", event, fields);
  },
  error: (event: string, fields: Fields = {}): void => {
    emit("error", event, fields);
  },
};
