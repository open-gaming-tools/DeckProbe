// target: sjc
// Closes the Quick Access panel through the first entry point the client has, and says which one.
(() => {
  const main = () => SteamUIStore?.WindowStore?.GamepadUIMainWindowInstance;
  const store = () => SteamUIStore?.GamepadUIStore ?? SteamUIStore?.MainWindowStore;
  const ways = [
    [main, "OnQuickAccessButtonPressed", "OnQuickAccessButtonPressed"],
    [main, "ToggleQuickAccessMenu", "ToggleQuickAccessMenu"],
    [store, "CloseQuickAccess", "GamepadUIStore.Close"],
    [store, "ToggleQuickAccessMenu", "GamepadUIStore.Toggle"],
    [() => SteamClient?.UI, "CloseQuickAccessMenu", "SteamClient.UI"],
    [() => SteamClient?.Overlay, "CloseQuickAccessMenu", "SteamClient.Overlay"],
  ];
  const press = () => {
    const found = ways.find(([owner, method]) => owner()?.[method]);
    if (!found) return "no-op";
    const [owner, method, name] = found;
    owner()[method]();
    return `closed:${name}`;
  };
  try {
    return press();
  } catch {
    return "no-op";
  }
})()
