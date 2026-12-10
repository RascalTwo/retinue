/** JSON lines, so a launchd log is greppable without a parser. */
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
