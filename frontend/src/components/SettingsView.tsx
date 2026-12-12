import { useCallback, useEffect, useState, type FormEvent } from "react";
import { authApi, searchApi, systemApi } from "../api/endpoints";
import type {
  ActorInfoResponse,
  ApiScope,
  ApiTokenCreatedResponse,
  ApiTokenResponse,
  AsyncTaskResponse,
  HealthResponse,
  SystemSettingsResponse,
} from "../types/api";
import { checkPasswordPolicy, formatBytes, formatDateTime } from "../utils/format";
import type { ConfirmDeleteRequest } from "./ConfirmDeleteModal";
import {
  IconCopy,
  IconKey,
  IconLock,
  IconLogOut,
  IconRefresh,
  IconShield,
  IconTrash,
} from "./Icons";
import { Modal } from "./Modal";

interface SettingsViewProps {
  actor: ActorInfoResponse;
  health: HealthResponse | null;
  settings: SystemSettingsResponse | null;
  onSettingsUpdated: (next: SystemSettingsResponse) => void;
  onRefreshHealth: () => Promise<void>;
  onLoggedOut: () => void;
  onTaskCreated: (task: AsyncTaskResponse) => void;
  onRequestDelete: (req: ConfirmDeleteRequest) => void;
  onToast: (kind: "success" | "error" | "info" | "warning", message: string) => void;
}

export function SettingsView({
  actor,
  health,
  settings,
  onSettingsUpdated,
  onRefreshHealth,
  onLoggedOut,
  onTaskCreated,
  onRequestDelete,
  onToast,
}: SettingsViewProps) {
  const [offlineBusy, setOfflineBusy] = useState(false);
  const [reindexBusy, setReindexBusy] = useState(false);

  // Change password state
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [pwBusy, setPwBusy] = useState(false);
  const [pwError, setPwError] = useState<string | null>(null);

  // API Tokens state
  const [tokens, setTokens] = useState<ApiTokenResponse[]>([]);
  const [tokensLoading, setTokensLoading] = useState(true);
  const [tokName, setTokName] = useState("");
  const [tokActorLabel, setTokActorLabel] = useState("agent");
  const [tokScopes, setTokScopes] = useState<ApiScope[]>(["read", "write"]);
  const [tokDays, setTokDays] = useState("90");
  const [tokBusy, setTokBusy] = useState(false);
  const [createdToken, setCreatedToken] = useState<ApiTokenCreatedResponse | null>(null);

  const loadTokens = useCallback(async () => {
    setTokensLoading(true);
    try {
      const list = await authApi.listTokens();
      setTokens(list);
    } catch (err) {
      onToast("error", err instanceof Error ? err.message : "加载 API Token 列表失败");
    } finally {
      setTokensLoading(false);
    }
  }, [onToast]);

  useEffect(() => {
    void loadTokens();
  }, [loadTokens]);

  const handleToggleOffline = async (nextValue: boolean) => {
    setOfflineBusy(true);
    try {
      await systemApi.updateSettings({ strict_offline_mode: nextValue });
      // Read committed settings after PATCH (backend inserts SystemSetting on first toggle without pre-flush)
      const confirmed = await systemApi.getSettings();
      onSettingsUpdated(confirmed);
      await onRefreshHealth();
      onToast(
        "success",
        confirmed.strict_offline_mode
          ? "已开启「严格离线模式」（禁止对外抓取网页）"
          : "已关闭「严格离线模式」",
      );
    } catch (err) {
      onToast("error", err instanceof Error ? err.message : "更新系统设置失败");
    } finally {
      setOfflineBusy(false);
    }
  };

  const handleReindexAll = async () => {
    setReindexBusy(true);
    try {
      const task = await searchApi.reindexAll();
      onToast("info", "已提交全库中文全文索引重建任务");
      onTaskCreated(task);
    } catch (err) {
      onToast("error", err instanceof Error ? err.message : "触发重建索引失败");
    } finally {
      setReindexBusy(false);
    }
  };

  const pwPolicy = checkPasswordPolicy(newPassword);

  const handleChangePassword = async (e: FormEvent) => {
    e.preventDefault();
    setPwError(null);
    if (!pwPolicy.valid) {
      setPwError("新密码至少 12 位，且须包含大小写字母、数字、特殊字符中的至少 3 类");
      return;
    }
    if (newPassword !== confirmPassword) {
      setPwError("两次输入的新密码不一致");
      return;
    }
    setPwBusy(true);
    try {
      await authApi.changePassword({
        current_password: currentPassword,
        new_password: newPassword,
      });
      setCurrentPassword("");
      setNewPassword("");
      setConfirmPassword("");
      onToast("success", "密码修改成功，其他历史会话已自动注销");
    } catch (err) {
      setPwError(err instanceof Error ? err.message : "修改密码失败");
    } finally {
      setPwBusy(false);
    }
  };

  const toggleScope = (scope: ApiScope) => {
    setTokScopes((prev) =>
      prev.includes(scope) ? prev.filter((s) => s !== scope) : [...prev, scope],
    );
  };

  const handleCreateToken = async (e: FormEvent) => {
    e.preventDefault();
    if (!tokName.trim()) {
      onToast("warning", "请填写 Token 名称");
      return;
    }
    if (tokScopes.length === 0) {
      onToast("warning", "请至少勾选一个权限范围");
      return;
    }
    const daysNum = tokDays.trim() ? Number.parseInt(tokDays.trim(), 10) : null;
    if (daysNum !== null && (Number.isNaN(daysNum) || daysNum < 1 || daysNum > 3650)) {
      onToast("warning", "有效期天数须为 1–3650 之间的整数（或留空永不过期）");
      return;
    }

    setTokBusy(true);
    try {
      const created = await authApi.createToken({
        name: tokName.trim(),
        actor_label: tokActorLabel.trim() || "agent",
        scopes: tokScopes,
        expires_in_days: daysNum,
      });
      setCreatedToken(created);
      setTokName("");
      await loadTokens();
    } catch (err) {
      onToast("error", err instanceof Error ? err.message : "签发 API Token 失败");
    } finally {
      setTokBusy(false);
    }
  };

  const handleCopyToken = async (raw: string) => {
    try {
      await navigator.clipboard.writeText(raw);
      onToast("success", "已复制一次性明文 API Token 到剪贴板");
    } catch {
      onToast("warning", "无法访问剪贴板，请手动选中上方明文复制");
    }
  };

  return (
    <div className="tm-full-view">
      <div className="tm-view-container">
        <div className="tm-view-header">
          <div>
            <h1 className="tm-view-title">系统设置与安全中心</h1>
            <div className="tm-help">
              后端仅绑定本机回环地址，数据目录物理分离，零遥测、零外部依赖
            </div>
          </div>
          <button
            type="button"
            className="tm-btn tm-btn-secondary tm-btn-sm"
            onClick={() => void onRefreshHealth()}
          >
            <IconRefresh size={14} />
            刷新健康检查
          </button>
        </div>

        {/* System Health & Offline Settings */}
        <div className="tm-form-grid">
          <div className="tm-card">
            <div className="tm-card-title">
              <span className="tm-row-flex">
                <IconShield size={15} />
                运行状态与存储配置
              </span>
              {health && (
                <span
                  className={`tm-pill ${health.status === "healthy" ? "tm-pill-green" : "tm-pill-red"}`}
                >
                  {health.status === "healthy" ? "健康" : health.status}
                </span>
              )}
            </div>
            <div className="tm-kv-grid">
              <div className="tm-kv-label">监听地址</div>
              <div className="tm-kv-value tm-mono">
                {health ? `${health.bind_host}:${health.bind_port}` : "127.0.0.1:8765"}
              </div>
              <div className="tm-kv-label">后端版本</div>
              <div className="tm-kv-value tm-mono">{health?.version || "—"}</div>
              <div className="tm-kv-label">SQLite WAL</div>
              <div className="tm-kv-value">
                {health?.database.ok ? "完整性校验通过" : "异常 / 未获取"}
              </div>
              <div className="tm-kv-label">磁盘剩余</div>
              <div className="tm-kv-value">
                {health
                  ? `${formatBytes(health.storage.disk_free_bytes)} / ${formatBytes(health.storage.disk_total_bytes)}`
                  : "—"}
              </div>
              <div className="tm-kv-label">数据目录</div>
              <div className="tm-kv-value tm-mono">{settings?.data_dir || "—"}</div>
              <div className="tm-kv-label">上传体积上限</div>
              <div className="tm-kv-value">
                文档 {formatBytes(settings?.max_document_bytes)} · 视频{" "}
                {formatBytes(settings?.max_video_bytes)}
              </div>
            </div>
            <div className="tm-help" style={{ marginTop: 8 }}>
              安全策略：数据目录路径仅可由本机安装程序或 .env 配置文件指定，禁止经由 Web 接口修改。
            </div>
          </div>

          <div className="tm-card" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <div className="tm-card-title">隐私离线策略与中文索引维护</div>
            <div
              style={{
                padding: 10,
                borderRadius: 6,
                background: "#f8fafc",
                border: "1px solid var(--border-subtle)",
              }}
            >
              <div className="tm-space-between">
                <div>
                  <div style={{ fontWeight: 600 }}>严格离线模式</div>
                  <div className="tm-help">
                    开启后立即禁止后端主动发起任何对外网页快照抓取请求
                  </div>
                </div>
                <label className="tm-row-flex" style={{ cursor: "pointer" }}>
                  <input
                    type="checkbox"
                    checked={Boolean(settings?.strict_offline_mode)}
                    disabled={offlineBusy || !settings}
                    onChange={(e) => void handleToggleOffline(e.target.checked)}
                  />
                  <span>{settings?.strict_offline_mode ? "已开启" : "未开启"}</span>
                </label>
              </div>
            </div>

            <div
              style={{
                padding: 10,
                borderRadius: 6,
                background: "#f8fafc",
                border: "1px solid var(--border-subtle)",
              }}
            >
              <div className="tm-space-between">
                <div>
                  <div style={{ fontWeight: 600 }}>重建中文全文检索索引（FTS5 + jieba）</div>
                  <div className="tm-help">
                    全库重新分词写入影子索引与 trigram 子串兜底表，在后台任务中异步执行
                  </div>
                </div>
                <button
                  type="button"
                  className="tm-btn tm-btn-secondary tm-btn-sm"
                  disabled={reindexBusy}
                  onClick={() => void handleReindexAll()}
                >
                  <IconRefresh size={13} />
                  {reindexBusy ? "提交中…" : "立即重建"}
                </button>
              </div>
            </div>

            <div
              style={{
                padding: 10,
                borderRadius: 6,
                background: "#fef2f2",
                border: "1px solid var(--danger-border)",
              }}
            >
              <div className="tm-space-between">
                <div>
                  <div style={{ fontWeight: 600, color: "#991b1b" }}>
                    一键登出所有会话（当前账号：{actor.username}）
                  </div>
                  <div className="tm-help" style={{ color: "#991b1b" }}>
                    立即吊销本账号在所有窗口与浏览器上的全部登录会话
                  </div>
                </div>
                <button
                  type="button"
                  className="tm-btn tm-btn-danger-outline tm-btn-sm"
                  onClick={() =>
                    onRequestDelete({
                      title: "确认登出所有会话",
                      targetType: "全部登录会话",
                      targetName: `账号 ${actor.username} 的所有活动会话`,
                      consequence: "所有已登录窗口将立即失效并退回登录页，需重新输入密码登录。",
                      confirmLabel: "确认全部登出",
                      onConfirm: async () => {
                        await authApi.logoutAll();
                        onLoggedOut();
                      },
                    })
                  }
                >
                  <IconLogOut size={13} />
                  全会话登出
                </button>
              </div>
            </div>
          </div>
        </div>

        {/* Change Password */}
        <div className="tm-card">
          <div className="tm-card-title">
            <span className="tm-row-flex">
              <IconLock size={15} />
              修改管理员密码（Argon2id）
            </span>
          </div>
          <form onSubmit={handleChangePassword} className="tm-form-grid">
            <div className="tm-field">
              <label className="tm-label">当前密码 *</label>
              <input
                type="password"
                className="tm-input"
                value={currentPassword}
                onChange={(e) => setCurrentPassword(e.target.value)}
                autoComplete="current-password"
                required
              />
            </div>
            <div className="tm-field">
              <label className="tm-label">新密码（≥12 位，含 3 类及以上字符）*</label>
              <input
                type="password"
                className="tm-input"
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
                autoComplete="new-password"
                required
              />
            </div>
            <div className="tm-field">
              <label className="tm-label">确认新密码 *</label>
              <input
                type="password"
                className="tm-input"
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
                autoComplete="new-password"
                required
              />
            </div>
            <div className="tm-field" style={{ justifyContent: "flex-end" }}>
              <button type="submit" className="tm-btn tm-btn-primary" disabled={pwBusy}>
                {pwBusy ? "正在更新密码…" : "更新密码"}
              </button>
            </div>
            {newPassword.length > 0 && (
              <div className="tm-field tm-field-full">
                <div className="tm-pw-rules" aria-live="polite">
                  <span className={pwPolicy.lengthOk ? "tm-pw-rule-ok" : "tm-pw-rule-no"}>
                    {pwPolicy.lengthOk ? "✓" : "○"} 长度 ≥ 12 位
                  </span>
                  <span className={pwPolicy.classesCount >= 3 ? "tm-pw-rule-ok" : "tm-pw-rule-no"}>
                    {pwPolicy.classesCount >= 3 ? "✓" : "○"} 字符类别 {pwPolicy.classesCount}/3+
                  </span>
                  <span className={pwPolicy.hasUpper ? "tm-pw-rule-ok" : "tm-pw-rule-no"}>
                    {pwPolicy.hasUpper ? "✓" : "○"} 大写字母
                  </span>
                  <span className={pwPolicy.hasLower ? "tm-pw-rule-ok" : "tm-pw-rule-no"}>
                    {pwPolicy.hasLower ? "✓" : "○"} 小写字母
                  </span>
                  <span className={pwPolicy.hasDigit ? "tm-pw-rule-ok" : "tm-pw-rule-no"}>
                    {pwPolicy.hasDigit ? "✓" : "○"} 数字
                  </span>
                  <span className={pwPolicy.hasSpecial ? "tm-pw-rule-ok" : "tm-pw-rule-no"}>
                    {pwPolicy.hasSpecial ? "✓" : "○"} 特殊字符
                  </span>
                </div>
              </div>
            )}
            {pwError && (
              <div className="tm-field tm-field-full">
                <div className="tm-alert tm-alert-error">{pwError}</div>
              </div>
            )}
          </form>
        </div>

        {/* Scoped API Tokens */}
        <div className="tm-card" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <div className="tm-card-title">
            <span className="tm-row-flex">
              <IconKey size={15} />
              独立可吊销 Scoped API Token（如 agent 服务身份）
            </span>
          </div>

          <form onSubmit={handleCreateToken} className="tm-form-grid">
            <div className="tm-field">
              <label className="tm-label">Token 名称 *</label>
              <input
                className="tm-input"
                value={tokName}
                onChange={(e) => setTokName(e.target.value)}
                placeholder="例如：muse-sync-2026"
                required
              />
            </div>
            <div className="tm-field">
              <label className="tm-label">服务身份标识 (actor_label)</label>
              <input
                className="tm-input tm-mono"
                value={tokActorLabel}
                onChange={(e) => setTokActorLabel(e.target.value)}
                placeholder="agent"
              />
            </div>
            <div className="tm-field">
              <label className="tm-label">权限作用域 (Scopes)</label>
              <div className="tm-checkbox-list">
                {(["read", "write", "admin"] as ApiScope[]).map((sc) => (
                  <label
                    key={sc}
                    className={`tm-check-pill ${tokScopes.includes(sc) ? "checked" : ""}`}
                  >
                    <input
                      type="checkbox"
                      checked={tokScopes.includes(sc)}
                      onChange={() => toggleScope(sc)}
                    />
                    {sc}
                  </label>
                ))}
              </div>
            </div>
            <div className="tm-field">
              <label className="tm-label">有效天数（留空则不过期）</label>
              <div className="tm-row-flex">
                <input
                  type="number"
                  min={1}
                  max={3650}
                  className="tm-input"
                  value={tokDays}
                  onChange={(e) => setTokDays(e.target.value)}
                />
                <button type="submit" className="tm-btn tm-btn-primary" disabled={tokBusy}>
                  {tokBusy ? "签发中…" : "签发新 Token"}
                </button>
              </div>
            </div>
          </form>

          {tokensLoading ? (
            <div className="tm-help">正在加载 Token 列表…</div>
          ) : tokens.length === 0 ? (
            <div className="tm-help">尚未签发任何 API Token。</div>
          ) : (
            <div className="tm-table-wrap">
              <table className="tm-table">
                <thead>
                  <tr>
                    <th>名称 / 身份</th>
                    <th>前缀</th>
                    <th>权限</th>
                    <th>状态 / 过期时间</th>
                    <th>最近使用</th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {tokens.map((t) => {
                    const revoked = Boolean(t.revoked_at);
                    return (
                      <tr key={t.id}>
                        <td>
                          <div style={{ fontWeight: 600 }}>{t.name}</div>
                          <div className="tm-help tm-mono">{t.actor_label}</div>
                        </td>
                        <td className="tm-mono">{t.token_prefix}…</td>
                        <td>{t.scopes.join(", ")}</td>
                        <td>
                          {revoked ? (
                            <span className="tm-pill tm-pill-red">
                              已吊销 ({formatDateTime(t.revoked_at)})
                            </span>
                          ) : (
                            <span className="tm-pill tm-pill-green">有效</span>
                          )}
                          <div className="tm-help">
                            过期：{t.expires_at ? formatDateTime(t.expires_at) : "长期有效"}
                          </div>
                        </td>
                        <td className="tm-help">{formatDateTime(t.last_used_at)}</td>
                        <td>
                          {!revoked && (
                            <button
                              type="button"
                              className="tm-btn tm-btn-danger-outline tm-btn-sm"
                              onClick={() =>
                                onRequestDelete({
                                  title: "吊销 API Token",
                                  targetType: "API Token",
                                  targetName: `${t.name} (${t.token_prefix}…)`,
                                  consequence:
                                    "吊销后使用该 Token 的外部服务（如远程代理）将立即失去访问权限，且无法恢复。",
                                  confirmLabel: "确认吊销 Token",
                                  onConfirm: async () => {
                                    await authApi.revokeToken(t.id);
                                    await loadTokens();
                                    onToast("success", `已吊销 API Token「${t.name}」`);
                                  },
                                })
                              }
                            >
                              <IconTrash size={13} />
                              吊销
                            </button>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>

      {/* One-Time Raw Token Reveal Modal (never saved in localStorage) */}
      <Modal
        open={createdToken !== null}
        size="md"
        title="API Token 签发成功（仅此一次显示明文）"
        subtitle="安全策略：后端仅存 SHA-256 哈希，前端绝不存入 localStorage；关闭本窗口后无法再次查看明文"
        onClose={() => setCreatedToken(null)}
        footer={
          <button
            type="button"
            className="tm-btn tm-btn-primary"
            onClick={() => setCreatedToken(null)}
          >
            我已妥善保存，关闭窗口
          </button>
        }
      >
        {createdToken && (
          <>
            <div className="tm-alert tm-alert-info">
              名称：<strong>{createdToken.name}</strong> · 身份：
              <span className="tm-mono">{createdToken.actor_label}</span> · 权限：
              {createdToken.scopes.join(", ")}
            </div>
            <div className="tm-row-flex">
              <input
                readOnly
                className="tm-input tm-mono"
                value={createdToken.raw_token}
                onFocus={(e) => e.currentTarget.select()}
              />
              <button
                type="button"
                className="tm-btn tm-btn-secondary"
                onClick={() => void handleCopyToken(createdToken.raw_token)}
              >
                <IconCopy size={14} />
                复制
              </button>
            </div>
          </>
        )}
      </Modal>
    </div>
  );
}
