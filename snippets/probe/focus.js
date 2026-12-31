// target: sjc
// The gamepad focus tree near the mount, the mount's neighbours and the host global's keys.
(() => {
  const doc = SteamUIStore.WindowStore.GamepadUIMainWindowInstance.BrowserWindow.document;
  const mount = doc.getElementById(args.mount);
  const navigation = () => {
    const nav = window.FocusNavController || window.GamepadNavTree?.m_context?.m_controller;
    const context = nav?.m_ActiveContext || nav?.m_LastActiveContext;
    return { nav, trees: context?.m_rgGamepadNavigationTrees || [] };
  };
  const { nav, trees } = navigation();
  const out = { hasController: !!nav, treeCount: trees.length };

  const elementOf = (node) => node.Element || node.m_element || node.m_Element;
  const childrenOf = (node) => node.m_rgChildren || node.Children || [];
  const NO_ELEMENT = { tag: null, cls: null, id: null, ti: null };
  const about = (el) => ({ tag: el.tagName, cls: String(el.className || "").slice(0, 80), id: el.id || "", ti: el.tabIndex });
  const holdsMount = (el) => (el && mount ? el.contains(mount) : null);
  const tree = (node, depth) => (!node || depth > 5 ? null : describe(node, depth));
  const branches = (children, depth) =>
    children.length && depth < 5 ? children.slice(0, 30).map((c) => tree(c, depth + 1)).filter(Boolean) : null;
  const describe = (node, depth) => {
    const el = elementOf(node);
    const children = childrenOf(node);
    const info = {
      d: depth,
      ...(el ? about(el) : NO_ELEMENT),
      fc: node.m_strFlowChildren || null,
      cc: children.length,
      cm: holdsMount(el),
    };
    const ch = branches(children, depth);
    if (ch) info.ch = ch;
    return info;
  };
  const mainTree = () => {
    const main = trees.find((t) => t.m_ID === "GamepadUI_Full_Root");
    return main ? tree(main.Root || main.m_Root || main, 0) : null;
  };
  const tops = mainTree();
  if (tops) out.mainTree = tops;

  const brief = (el) => ({ tag: el.tagName, cls: String(el.className || "").slice(0, 80), id: el.id || "", ti: el.tabIndex });
  // React keeps its record of a DOM node on the node itself, and that record points back to it.
  const hasReactNode = (el) => Object.keys(el).some((k) => el[k]?.stateNode === el);
  const mountFacts = () => {
    const rows = mount.querySelectorAll(args.row);
    const facts = { mountChildren: mount.childElementCount, rowCount: rows.length };
    if (rows.length) facts.firstRow = { ...brief(rows[0]), hasFiber: hasReactNode(rows[0]) };
    const siblings = Array.from(mount.parentElement?.children ?? []);
    const at = siblings.indexOf(mount);
    facts.mountSiblings = { total: siblings.length, mountIdx: at, near: siblings.slice(Math.max(0, at - 2), at + 3).map(brief) };
    facts.cardCount = mount.querySelectorAll(args.card).length;
    return facts;
  };
  Object.assign(out, mount ? mountFacts() : { mountExists: false });

  const hostFacts = () => {
    const host = args.hostGlobal ? window[args.hostGlobal] : undefined;
    return host ? { hasHostGlobal: true, hostGlobalKeys: Object.keys(host).slice(0, 40) } : { hasHostGlobal: false };
  };
  return Object.assign(out, hostFacts());
})()
