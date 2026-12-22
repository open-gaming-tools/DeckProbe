// target: sjc
// Goes to the Library's Home through the first way that works, and says which one.
(() => {
  const home = "/library/home";
  const main = () => SteamUIStore?.WindowStore?.GamepadUIMainWindowInstance;
  const ways = [
    [
      "instance.Navigate",
      () => {
        if (!main()?.Navigate) return false;
        main().Navigate(home);
        return true;
      },
    ],
    [
      "navigator.Home",
      () => {
        if (!main()?.m_Navigator?.Home) return false;
        main().m_Navigator.Home();
        return true;
      },
    ],
    [
      "steamclient",
      () => {
        SteamClient.Navigation.Navigate(home);
        return true;
      },
    ],
    [
      "router",
      () => {
        Router.Navigate(home);
        return true;
      },
    ],
  ];
  const works = (way) => {
    try {
      return way();
    } catch {
      return false;
    }
  };
  const found = ways.find(([, way]) => works(way));
  return found ? found[0] : "failed";
})()
