import type { BibFormat, ItemType, NoteType, ReadingStatus } from "../types/api";

export const ITEM_TYPE_LABELS: Record<ItemType, string> = {
  journal_article: "期刊论文",
  thesis: "学位论文",
  book: "专著/图书",
  conference: "会议论文",
  report: "研究报告",
  webpage: "网页档案",
  policy_doc: "政策法规",
  interview: "访谈实录",
  case_archive: "涉企案例",
  other: "其他资料",
};

export const ITEM_TYPES: ItemType[] = [
  "journal_article",
  "thesis",
  "book",
  "conference",
  "report",
  "webpage",
  "policy_doc",
  "interview",
  "case_archive",
  "other",
];

export const READING_STATUS_LABELS: Record<ReadingStatus, string> = {
  unread: "未读",
  skimming: "略读",
  deep_read: "精读",
  cited: "已引用",
};

export const READING_STATUSES: ReadingStatus[] = ["unread", "skimming", "deep_read", "cited"];

export const NOTE_TYPE_LABELS: Record<NoteType, string> = {
  general: "常规笔记",
  summary: "精读摘要",
  review_matrix: "文献综述矩阵",
  excerpt: "关键摘录",
};

export const BIB_FORMAT_LABELS: Record<BibFormat, string> = {
  auto: "自动识别（推荐）",
  ris: "RIS (.ris)",
  bibtex: "BibTeX (.bib)",
  endnote: "EndNote (.enw)",
  noteexpress: "NoteExpress (.net)",
  csl_json: "CSL-JSON (.json)",
};

export const TASK_TYPE_LABELS: Record<string, string> = {
  batch_upload: "批量文献上传",
  bibliography_import: "题录批量导入",
  web_snapshot: "网页离线快照",
  fts_reindex_all: "全库中文索引重建",
};

export const TASK_STATUS_LABELS: Record<string, string> = {
  pending: "排队中",
  running: "执行中",
  completed: "已完成",
  failed: "失败",
  cancelled: "已取消",
};

export const MATCH_LEVEL_LABELS: Record<string, string> = {
  exact_sha256: "文件哈希完全一致",
  exact_doi: "DOI 精确重复",
  exact_url: "网页链接已归档",
  fuzzy_title_author: "题名/作者高度相似",
};

export const ANNOTATION_COLORS: Array<{ id: string; label: string; hex: string }> = [
  { id: "yellow", label: "重点黄", hex: "#fef08a" },
  { id: "green", label: "结论绿", hex: "#bbf7d0" },
  { id: "blue", label: "方法蓝", hex: "#bfdbfe" },
  { id: "pink", label: "质疑粉", hex: "#fbcfe8" },
  { id: "purple", label: "理论紫", hex: "#ddd6fe" },
];

export const PRESET_TAG_COLORS = [
  "#2563eb",
  "#0891b2",
  "#059669",
  "#d97706",
  "#dc2626",
  "#7c3aed",
  "#db2777",
  "#475569",
];

/** Structured custom_metadata fields for non-traditional academic materials (BRIEF v2). */
export const CUSTOM_METADATA_TEMPLATES: Partial<
  Record<ItemType, Array<{ key: string; label: string; placeholder: string }>>
> = {
  policy_doc: [
    { key: "issuing_authority", label: "发文机关", placeholder: "如：临江市临江区人民政府办公室" },
    { key: "document_number", label: "发文字号", placeholder: "如：临江区政府办〔2025〕12号" },
    { key: "effective_date", label: "实施日期", placeholder: "如：2025-06-01" },
    { key: "authority_level", label: "效力层级", placeholder: "如：地方规范性文件 / 部门规章" },
  ],
  interview: [
    { key: "interviewee_code", label: "受访对象编码", placeholder: "脱敏代号，如：INT-BA-01" },
    { key: "organization_type", label: "单位属性", placeholder: "如：区数据局 / 辖区科技企业" },
    { key: "interview_time_mode", label: "访谈时间与方式", placeholder: "如：2025-08-14 半结构化面谈" },
    { key: "verification_status", label: "核验状态", placeholder: "如：已录音转写并交叉核验" },
  ],
  case_archive: [
    { key: "case_subject_code", label: "涉案主体脱敏代号", placeholder: "如：ENT-A（某智能制造企业）" },
    { key: "infringement_type", label: "侵权类型", placeholder: "如：恶意谣言 / 商业诋毁 / 黑公关" },
    { key: "event_timeline", label: "事件时间轴", placeholder: "如：2025-04 爆发 → 48h 联动处置" },
    { key: "disposal_measures", label: "处置举措", placeholder: "如：数字快处通道 + 平台下架 + 司法固证" },
  ],
};

export function formatBytes(bytes: number | null | undefined): string {
  if (bytes == null || !Number.isFinite(bytes) || bytes < 0) return "0 B";
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let val = bytes / 1024;
  let idx = 0;
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024;
    idx += 1;
  }
  return `${val.toFixed(val >= 100 ? 0 : 1)} ${units[idx]}`;
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function formatDateTimeSeconds(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

export interface PasswordPolicyStatus {
  lengthOk: boolean;
  hasUpper: boolean;
  hasLower: boolean;
  hasDigit: boolean;
  hasSpecial: boolean;
  classesCount: number;
  valid: boolean;
}

export function checkPasswordPolicy(password: string): PasswordPolicyStatus {
  const lengthOk = password.length >= 12 && password.length <= 128;
  const hasUpper = /[A-Z]/.test(password);
  const hasLower = /[a-z]/.test(password);
  const hasDigit = /\d/.test(password);
  const hasSpecial = /[^A-Za-z0-9]/.test(password);
  const classesCount = [hasUpper, hasLower, hasDigit, hasSpecial].filter(Boolean).length;
  return {
    lengthOk,
    hasUpper,
    hasLower,
    hasDigit,
    hasSpecial,
    classesCount,
    valid: lengthOk && classesCount >= 3,
  };
}
