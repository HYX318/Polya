// One research page and its pending author edits.

export const edits = {
  dirty: false,
  panelDirty: false,
  ticket: null,
  sourceKey: "",
  modelMenu: /** @type {import("./models.js").ModelMenu} */ ({}),
  providerDrafts: {},
  refs: [],
};

export const page = {
  token: "",
  route: "",
  tab: "",
  model: /** @type {import("../../contracts").ResearchOverview & {id: string, setup: boolean}} */ (null),
  catalog: /** @type {import("../../contracts").ResearchCatalog} */ (null),
  busy: false,
  loading: false,
};

export const dirtyNow = () => edits.dirty || edits.panelDirty;
