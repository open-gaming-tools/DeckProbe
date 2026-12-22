// target: sjc
// Opens the Quick Access panel through the first entry point the client has, and says which one.
(() => {
  const main = () => SteamUIStore?.WindowStore?.GamepadUIMainWindowInstance;
  const store = () => SteamUIStore?.GamepadUIStore ?? SteamUIStore?.MainWindowStore;
  const ways = [
    [main, "OnQuickAccessButtonPressed", "OnQuickAccessButtonPressed"],
    [main, "ToggleQuickAccessMenu", "ToggleQuickAccessMenu"],
    [store, "OpenQuickAccess", "GamepadUIStore.OpenQuickAccess"],
    [store, "ToggleQuickAccessMenu", "GamepadUIStore.Toggle"],
    [() => SteamClient?.UI, "OpenQuickAccessMenu", "SteamClient.UI"],
    [() => SteamClient?.Overlay, "OpenQuickAccessMenu", "SteamClient.Overlay"],
  ];
  const press = () => {
    const found = ways.find(([owner, method]) => owner()?.[method]);
    if (!found) {
      window.dispatchEvent(new CustomEvent("gamepadbutton", { detail: { button: "qam", pressed: true } }));
      return "ok:event";
    }
    const [owner, method, name] = found;
    owner()[method]();
    return `ok:${name}`;
  };
  try {
    return press();
  } catch (e) {
    return `error:${String(e)}`;
  }
})()
