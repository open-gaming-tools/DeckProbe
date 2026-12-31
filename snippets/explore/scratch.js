// The globals DeckProbe leaves in a context; with `args.remove`, deletes them.
(() => {
  const ours = Object.keys(globalThis).filter((k) => k.startsWith("__deckprobe_") || k.startsWith("__shProbe_"));
  if (args.remove) for (const key of ours) delete globalThis[key];
  return { globals: ours, removed: !!args.remove };
})()
