// State for one editor tab. Each request counter invalidates older async results.

/** @typedef {import("../../contracts").ReviewTask} ReviewTask */
/** @typedef {import("../../contracts").Workspace} Workspace */
/** @typedef {import("../../contracts").FileEntry} FileEntry */
/** @typedef {import("../../contracts").Outline} Outline */

function emptyWorkspace() {
  return {
    pdf: {
      build: /** @type {import("../../contracts").Build} */ ({}),
      active: "",
      shown: "",
      building: false,
    },

    reader: {
      selection: null,
      request: 0,
      key: "",
      mainPreamble: null,
      locations: [],
    },

    jobs: {
      task: /** @type {ReviewTask} */ (null),
      history: [],
      changes: [],
      submitting: false,
      version: "",
      openedTaskId: "",
      writingDraft: false,
      request: 0,
      highlight: true,
    },

    scope: {
      claim: null,
      activeRanges: [],
      keptRanges: [],
      labelTarget: "",
      revision: "",
      selectedParagraphs: [],
      version: 0,
      selecting: false,
      wholeSelected: false,
    },

    buffer: {
      file: null,
      base: "",
      raw: "",
      revision: "",
      external: null,
      request: 0,
      deferSelection: false,
      selectedResource: "",
      switching: false,
    },

    desk: {
      session: null,
      workspace: /** @type {Workspace} */ (null),
      files: /** @type {FileEntry[]} */ ([]),
      outline: /** @type {Outline} */ (null),
      nav: "outline",
      view: "reader",
      prefs: /** @type {import("../../contracts").Preferences} */ ({}),
      recent: [],
      epoch: 0,
    },
  };
}

export const { pdf, reader, jobs, scope, buffer, desk } = emptyWorkspace();
export const needsReviewServer = () => !desk.session?.math_writing || !desk.session.independent_polish_review;
export const expandedFolders = new Set();
export const dirty = () => !!buffer.file && buffer.raw !== buffer.base;

export function trackedSource() {
  return desk.files.find(f => f.id === desk.workspace?.main_id);
}

/** Reset all manuscript data together. Serial numbers must never be reused. */
export function beginWorkspace(workspace) {
  if (desk.workspace?.id !== workspace?.id) expandedFolders.clear();
  const next = emptyWorkspace();
  Object.assign(desk, next.desk, {
    workspace,
    epoch: desk.epoch + 1,
    session: desk.session,
    recent: desk.recent,
  });
  Object.assign(scope, next.scope, { version: scope.version + 1 });
  Object.assign(jobs, next.jobs, { request: jobs.request + 1, highlight: jobs.highlight });
  Object.assign(reader, next.reader, { request: reader.request + 1 });
  // chooseFile holds this guard while enter() loads the new main document.
  Object.assign(buffer, next.buffer, { request: buffer.request + 1, switching: buffer.switching });
  Object.assign(pdf, next.pdf);
  return desk.epoch;
}
