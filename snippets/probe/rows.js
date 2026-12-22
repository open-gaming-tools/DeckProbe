// target: sjc
// The project's rows under its mount, with their titles and card counts.
(() => {
  const doc = SteamUIStore.WindowStore.GamepadUIMainWindowInstance.BrowserWindow.document;
  const mount = doc.getElementById(args.mount);
  if (!mount) return { hasMount: false };
  const rows = Array.from(mount.querySelectorAll(args.row));
  return {
    hasMount: true,
    rowCount: rows.length,
    rows: rows.map((row) => ({
      title: row.previousElementSibling ? row.previousElementSibling.textContent.trim() : null,
      cards: row.querySelectorAll(args.card).length,
    })),
  };
})()
