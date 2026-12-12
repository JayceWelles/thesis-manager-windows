/**
 * Slice 1 Frontend Regression Tests (M-01 ~ M-04, L-01 & Security Redlines).
 * Zero additional npm dependencies: runs on Node 24's built-in `node --test`
 * using the existing Vite-bundled `esbuild` and `react-dom/server`.
 */

import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { build } from "esbuild";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

const FRONTEND_ROOT = path.resolve(import.meta.dirname, "..");
const SRC_ROOT = path.join(FRONTEND_ROOT, "src");

const cacheParent = path.join(FRONTEND_ROOT, "node_modules", ".cache");
fs.mkdirSync(cacheParent, { recursive: true });
const tmpDir = fs.mkdtempSync(path.join(cacheParent, "tm-slice1-tests-"));
let moduleCounter = 0;

async function loadTsModule(relPath) {
  const entryPoint = path.join(SRC_ROOT, relPath);
  const outfile = path.join(tmpDir, `mod_${moduleCounter++}.mjs`);
  await build({
    entryPoints: [entryPoint],
    bundle: true,
    format: "esm",
    platform: "node",
    jsx: "automatic",
    external: ["react", "react-dom", "react/jsx-runtime"],
    outfile,
    logLevel: "silent",
  });
  return import(pathToFileURL(outfile).href);
}

test.after(() => {
  fs.rmSync(tmpDir, { recursive: true, force: true });
});

// ==================== M-01: Destructive replace confirmation ====================

test("M-01: UploadImportModal routes on_duplicate='replace' strictly through ConfirmDeleteModal", () => {
  const src = fs.readFileSync(path.join(SRC_ROOT, "components/UploadImportModal.tsx"), "utf8");
  const appSrc = fs.readFileSync(path.join(SRC_ROOT, "App.tsx"), "utf8");

  // Type-level guard: runSingleUpload must NOT accept "replace"
  assert.match(
    src,
    /const runSingleUpload = async \(mode: "detect" \| "keep_both" \| "merge"\)/,
    "runSingleUpload must exclude 'replace' so it cannot bypass confirmation",
  );
  assert.doesNotMatch(
    src,
    /runSingleUpload\(["']replace["']\)/,
    "Replace button must never invoke runSingleUpload('replace') directly",
  );

  // Replace button uses danger styling and calls requestReplaceConfirmation
  assert.match(src, /onClick=\{\(\) => void requestReplaceConfirmation\(\)\}/);
  assert.match(src, /className="tm-btn tm-btn-danger-outline tm-btn-sm"[\s\S]*?替换目标文献主文件/);

  // requestReplaceConfirmation fetches target literature, reads primary file, and opens ConfirmDeleteModal
  assert.match(src, /const latestTarget = await literatureApi\.get\(targetId\)/);
  assert.match(src, /onRequestDelete\(\{[\s\S]*?on_duplicate:\s*"replace"/);
  assert.match(src, /将从本地磁盘永久删除且不可恢复/);

  // App.tsx passes onRequestDelete to UploadImportModal
  assert.match(appSrc, /<UploadImportModal[\s\S]*?onRequestDelete=\{setDeleteReq\}/);
});

// ==================== M-02: selectedDetail sync & ghost taxonomy UUID prevention ====================

test("M-02: filterValidTaxonomyIds strips deleted/stale UUIDs and deduplicates", async () => {
  const { filterValidTaxonomyIds } = await loadTsModule("utils/customMetadata.ts");
  const valid = new Set(["col-1", "col-2"]);
  const filtered = filterValidTaxonomyIds(["col-1", "deleted-uuid-404", "col-2", "col-1"], valid);
  assert.deepEqual(filtered, ["col-1", "col-2"]);
  assert.deepEqual(filterValidTaxonomyIds(["deleted-only"], valid), []);
});

test("M-02: DetailInspector never renders raw UUIDs for deleted collections or tags", async () => {
  const { DetailInspector } = await loadTsModule("components/DetailInspector.tsx");
  const ghostColId = "11111111-2222-3333-4444-555555555555";
  const ghostTagId = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee";

  const html = renderToStaticMarkup(
    React.createElement(DetailInspector, {
      literature: {
        id: "lit-1",
        item_type: "journal_article",
        title: "测试文献标题",
        authors: ["张三"],
        year: 2025,
        journal_or_venue: "中国行政管理",
        volume: "",
        issue: "",
        pages: "",
        publisher: "",
        doi: "",
        isbn: "",
        url: "",
        accessed_date: "",
        abstract: "",
        keywords: [],
        language: "zh",
        custom_metadata: {},
        csl_json: {},
        reading_status: "unread",
        importance: 0,
        primary_file_id: null,
        snapshot_html_file_id: null,
        snapshot_fetched_at: null,
        has_full_text: false,
        files: [],
        collection_ids: ["col-live", ghostColId],
        tag_ids: ["tag-live", ghostTagId],
        version: 1,
        created_by: "admin",
        updated_by: "admin",
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
      },
      loading: false,
      collections: [
        {
          id: "col-live",
          name: "有效分类",
          parent_id: null,
          description: "",
          sort_order: 0,
          version: 1,
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-01T00:00:00Z",
        },
      ],
      tags: [
        {
          id: "tag-live",
          name: "有效标签",
          color: "#2563eb",
          version: 1,
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-01T00:00:00Z",
        },
      ],
      onEditLiterature: () => {},
      onLiteratureUpdated: () => {},
      onLiteratureDeleted: () => {},
      onRequestDelete: () => {},
      onConflict: () => {},
      onToast: () => {},
    }),
  );

  assert.ok(html.includes("有效分类"));
  assert.ok(html.includes("有效标签"));
  assert.ok(!html.includes(ghostColId), "Deleted collection UUID must not render in DetailInspector");
  assert.ok(!html.includes(ghostTagId), "Deleted tag UUID must not render in DetailInspector");
});

test("M-02: App.tsx refreshes selectedDetail across taxonomy, library change, manual refresh, and clears on 404", () => {
  const appSrc = fs.readFileSync(path.join(SRC_ROOT, "App.tsx"), "utf8");
  assert.match(
    appSrc,
    /onRefreshTaxonomy=\{async \(\) => \{[\s\S]*?refreshSelectedDetail(?:Ref\.current)?\(\)/,
  );
  assert.match(appSrc, /onRefresh=\{\(\) => \{[\s\S]*?refreshSelectedDetail(?:Ref\.current)?\(\)/);
  assert.match(
    appSrc,
    /onLibraryChanged=\{\(\) => \{[\s\S]*?refreshSelectedDetail(?:Ref\.current)?\(\)/,
  );
  assert.match(appSrc, /err instanceof ApiError && err\.status === 404[\s\S]*?setSelectedId/);
});

// ==================== M-03: Async task linkage & global count integrity ====================

test("M-03: taskState transitions detect fast completion, background idle, and protect global count from filtered views", async () => {
  const {
    computeActiveTaskTransition,
    shouldPublishGlobalActiveCount,
    countActiveTasks,
    isTaskActiveStatus,
  } = await loadTsModule("utils/taskState.ts");

  assert.equal(isTaskActiveStatus("pending"), true);
  assert.equal(isTaskActiveStatus("running"), true);
  assert.equal(isTaskActiveStatus("completed"), false);
  assert.equal(isTaskActiveStatus("failed"), false);
  assert.equal(isTaskActiveStatus("cancelled"), false);

  // Fast task completion race: handleTaskCreated bumps prevCount=1; first poll returns 0 -> becameIdle=true
  assert.deepEqual(computeActiveTaskTransition(1, 0), { nextCount: 0, becameIdle: true });
  // Multiple tasks: 2 -> 1 is not idle yet; 1 -> 0 becomes idle
  assert.deepEqual(computeActiveTaskTransition(2, 1), { nextCount: 1, becameIdle: false });
  assert.deepEqual(computeActiveTaskTransition(0, 0), { nextCount: 0, becameIdle: false });
  assert.deepEqual(computeActiveTaskTransition(0, 2), { nextCount: 2, becameIdle: false });
  assert.deepEqual(computeActiveTaskTransition(1, -3), { nextCount: 0, becameIdle: true });

  // Filtered views in TasksView MUST NOT clobber global active count
  assert.equal(shouldPublishGlobalActiveCount(""), true);
  assert.equal(shouldPublishGlobalActiveCount("   "), true);
  assert.equal(shouldPublishGlobalActiveCount("completed"), false);
  assert.equal(shouldPublishGlobalActiveCount("failed"), false);
  assert.equal(shouldPublishGlobalActiveCount("cancelled"), false);

  assert.equal(
    countActiveTasks([
      { status: "pending" },
      { status: "running" },
      { status: "completed" },
      { status: "failed" },
    ]),
    2,
  );
});

test("M-03: TasksView never executes parent callbacks inside setTasks state updater", () => {
  const src = fs.readFileSync(path.join(SRC_ROOT, "components/TasksView.tsx"), "utf8");
  assert.doesNotMatch(
    src,
    /setTasks\(\(prev\)\s*=>\s*\{[\s\S]*?onTaskCompleted/,
    "setTasks updater must be a pure function with zero side effects",
  );
  assert.match(src, /shouldPublishGlobalActiveCount\(statusFilter\)/);
});

// ==================== M-04: Stacked modal Escape closes only topmost ====================

test("M-04: modalStack guarantees Escape closes only topmost modal and maintains monotonic z-index layers", async () => {
  const {
    allocateModalId,
    pushModal,
    removeModal,
    isTopModal,
    getModalLayer,
    getOpenModalStackSnapshot,
    resetModalStackForTesting,
  } = await loadTsModule("utils/modalStack.ts");

  resetModalStackForTesting();

  const editModalId = allocateModalId();
  const conflictModalId = allocateModalId();
  const closed = [];

  const layer1 = pushModal(editModalId);
  assert.equal(layer1, 1);
  assert.equal(isTopModal(editModalId), true);

  // ConflictModal opens on top of LiteratureFormModal
  const layer2 = pushModal(conflictModalId);
  assert.equal(layer2, 2);
  assert.ok(layer2 > layer1);
  assert.equal(isTopModal(editModalId), false);
  assert.equal(isTopModal(conflictModalId), true);
  assert.deepEqual([...getOpenModalStackSnapshot()], [editModalId, conflictModalId]);

  // Simulate Escape broadcast to both window listeners
  const handleEscapeFor = (id, label) => {
    if (!isTopModal(id)) return;
    closed.push(label);
    removeModal(id);
  };

  // First Escape: listener for editModal fires first (older listener), then conflictModal
  handleEscapeFor(editModalId, "edit");
  handleEscapeFor(conflictModalId, "conflict");
  assert.deepEqual(closed, ["conflict"], "First Escape must close ONLY top ConflictModal");
  assert.equal(isTopModal(editModalId), true, "Underlying edit modal must remain open & become top");

  // Second Escape now closes edit modal
  handleEscapeFor(editModalId, "edit");
  assert.deepEqual(closed, ["conflict", "edit"]);
  assert.deepEqual([...getOpenModalStackSnapshot()], []);

  // Non-LIFO layering: open A(1), B(2), remove A, open C -> C must get layer 3 > B(2)
  const a = allocateModalId();
  const b = allocateModalId();
  const c = allocateModalId();
  pushModal(a);
  pushModal(b);
  removeModal(a);
  const layerC = pushModal(c);
  assert.ok(layerC > getModalLayer(b), `Expected layerC (${layerC}) > layerB (${getModalLayer(b)})`);
});

// ==================== L-01: custom_metadata fidelity, .caj accept & ConflictModal catch ====================

test("L-01: customMetadata preserves non-string JSON types and cleans up template fields on itemType switch", async () => {
  const {
    initCustomMetadataState,
    switchCustomMetadataItemType,
    buildCustomMetadataPayload,
  } = await loadTsModule("utils/customMetadata.ts");

  // 1) Round-trip preserves booleans, numbers, null, arrays, nested objects untouched
  const original = {
    issuing_authority: "临江市临江区数据局",
    document_number: "临江网〔2025〕8号",
    muse_verified: true,
    relevance_score: 96.5,
    review_matrix: { theme: "敏捷治理", cited_in_chapters: [2, 4] },
    nullable_flag: null,
  };
  const initState = initCustomMetadataState("policy_doc", original);
  const roundTrip = buildCustomMetadataPayload("policy_doc", initState);
  assert.deepStrictEqual(roundTrip, original);
  assert.strictEqual(typeof roundTrip.muse_verified, "boolean");
  assert.strictEqual(typeof roundTrip.relevance_score, "number");
  assert.strictEqual(roundTrip.nullable_flag, null);

  // 2) Editing one template field preserves non-template JSON types
  const editedState = {
    ...initState,
    templateDraft: { ...initState.templateDraft, issuing_authority: "临江市数据局" },
    dirtyTemplateKeys: new Set(["issuing_authority"]),
  };
  const afterEdit = buildCustomMetadataPayload("policy_doc", editedState);
  assert.equal(afterEdit.issuing_authority, "临江市数据局");
  assert.strictEqual(afterEdit.muse_verified, true);
  assert.strictEqual(afterEdit.relevance_score, 96.5);
  assert.deepStrictEqual(afterEdit.review_matrix, { theme: "敏捷治理", cited_in_chapters: [2, 4] });

  // 3) Switching itemType from policy_doc -> journal_article drops policy_doc template keys
  //    while preserving non-template structured metadata
  const switched = switchCustomMetadataItemType(editedState, "journal_article", {
    item_type: "policy_doc",
    custom_metadata: original,
  });
  const afterSwitch = buildCustomMetadataPayload("journal_article", switched);
  assert.equal("issuing_authority" in afterSwitch, false);
  assert.equal("document_number" in afterSwitch, false);
  assert.strictEqual(afterSwitch.muse_verified, true);
  assert.deepStrictEqual(afterSwitch.review_matrix, { theme: "敏捷治理", cited_in_chapters: [2, 4] });

  // 4) New form: enter policy_doc fields, then switch to journal_article -> completely clean {}
  const newPolicy = initCustomMetadataState("policy_doc");
  const filledNewPolicy = {
    ...newPolicy,
    templateDraft: { issuing_authority: "某机关", document_number: "001" },
    dirtyTemplateKeys: new Set(["issuing_authority", "document_number"]),
  };
  const switchedNew = switchCustomMetadataItemType(filledNewPolicy, "journal_article", null);
  assert.deepStrictEqual(buildCustomMetadataPayload("journal_article", switchedNew), {});

  // 5) Unedited non-string value in a template key keeps its original JSON type
  const weirdOrig = { issuing_authority: ["机关A", "机关B"] };
  const weirdState = initCustomMetadataState("policy_doc", weirdOrig);
  assert.deepStrictEqual(buildCustomMetadataPayload("policy_doc", weirdState), weirdOrig);
});

test("L-01: UPLOAD_FILE_ACCEPT includes .caj/.avi/.ogg and isCajFilename detects CAJ case-insensitively", async () => {
  const { UPLOAD_FILE_ACCEPT, isCajFilename } = await loadTsModule(
    "components/UploadImportModal.tsx",
  );
  const exts = UPLOAD_FILE_ACCEPT.split(",");
  for (const required of [".pdf", ".docx", ".caj", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".svg", ".mp4", ".webm", ".mov", ".mkv", ".avi", ".ogg"]) {
    assert.ok(exts.includes(required), `UPLOAD_FILE_ACCEPT missing ${required}`);
  }
  assert.ok(!exts.includes(".txt"), "UPLOAD_FILE_ACCEPT must not include unsupported .txt");
  assert.ok(!exts.includes(".docm"), "UPLOAD_FILE_ACCEPT must not include macro .docm");

  assert.equal(isCajFilename("知网论文.caj"), true);
  assert.equal(isCajFilename("TEST.CAJ"), true);
  assert.equal(isCajFilename("paper.pdf"), false);
  assert.equal(isCajFilename("caj_report.docx"), false);
});

test("L-01: ConflictModal catches errors in onReloadLatest and onForceSaveWithLatestVersion", () => {
  const src = fs.readFileSync(path.join(SRC_ROOT, "components/ConflictModal.tsx"), "utf8");
  assert.match(src, /const handleReload = async \(\) => \{[\s\S]*?try \{[\s\S]*?await current\.onReloadLatest\(\)[\s\S]*?\} catch \(err\)/);
  assert.match(src, /const handleForceSave = async \(\) => \{[\s\S]*?try \{[\s\S]*?await current\.onForceSaveWithLatestVersion!\(latestVersion\)[\s\S]*?\} catch \(err\)/);
});

// ==================== Security Redlines Regression Guard ====================

test("Security redlines: XSS highlight parser, URL/CSS sanitizers, and zero unsafe DOM/storage/CDN usage", async () => {
  const { renderHighlightedSnippet, isSafeHttpUrl, sanitizeCssColor } = await loadTsModule(
    "utils/safety.tsx",
  );

  // XSS snippet escaping
  const xssHtml = renderToStaticMarkup(
    React.createElement(
      "div",
      null,
      renderHighlightedSnippet(
        "&lt;script&gt;alert(1)&lt;/script&gt; 关于 <mark>敏捷治理</mark> &amp; <mark>&lt;img onerror=alert(2)&gt;</mark>",
      ),
    ),
  );
  assert.ok(!xssHtml.includes("<script>"), "Raw <script> tag must never appear in rendered output");
  assert.ok(!xssHtml.includes("<img"), "Raw <img> tag must never appear in rendered output");
  assert.ok(xssHtml.includes('<mark class="tm-highlight">敏捷治理</mark>'));

  // URL protocol allowlist
  assert.equal(isSafeHttpUrl("https://example.gov.cn/policy"), true);
  assert.equal(isSafeHttpUrl("http://example.org/a"), true);
  assert.equal(isSafeHttpUrl("javascript:alert(1)"), false);
  assert.equal(isSafeHttpUrl("data:text/html,<script>alert(1)</script>"), false);
  assert.equal(isSafeHttpUrl("vbscript:msgbox(1)"), false);

  // CSS color sanitizer
  assert.equal(sanitizeCssColor("#2563eb"), "#2563eb");
  assert.equal(sanitizeCssColor("yellow"), "yellow");
  assert.equal(sanitizeCssColor("red; background: url(https://evil.test)"), "#3b82f6");

  // Full source tree scan for redline violations
  const walk = (dir) => {
    const out = [];
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) out.push(...walk(full));
      else if (/\.(ts|tsx|css)$/.test(entry.name)) out.push(full);
    }
    return out;
  };
  for (const file of walk(SRC_ROOT)) {
    const content = fs.readFileSync(file, "utf8");
    const rel = path.relative(SRC_ROOT, file);
    const codeOnly = content
      .replace(/\/\*[\s\S]*?\*\//g, "")
      .replace(/\/\/[^\n]*/g, "");
    assert.ok(!codeOnly.includes("dangerouslySetInnerHTML"), `${rel} contains dangerouslySetInnerHTML`);
    assert.ok(!/\.innerHTML\b/.test(codeOnly), `${rel} contains .innerHTML`);
    assert.ok(!/\beval\s*\(/.test(codeOnly), `${rel} contains eval(`);
    assert.ok(
      !/\b(?:localStorage|sessionStorage)\s*[.[]/.test(codeOnly),
      `${rel} accesses localStorage/sessionStorage`,
    );
    assert.ok(!/allow-scripts/.test(codeOnly), `${rel} references allow-scripts in sandbox`);
    assert.ok(
      !/https?:\/\/(cdn\.|fonts\.googleapis|unpkg\.|cdnjs\.|jsdelivr)/i.test(codeOnly),
      `${rel} references external CDN`,
    );
  }
});
