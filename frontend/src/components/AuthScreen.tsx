import { useEffect, useState, type FormEvent } from "react";
import { ApiError } from "../api/client";
import { authApi } from "../api/endpoints";
import type { ActorInfoResponse, SetupStatusResponse } from "../types/api";
import { checkPasswordPolicy } from "../utils/format";
import { IconAlertTriangle, IconBook, IconLock, IconShield } from "./Icons";

interface AuthScreenProps {
  setupStatus: SetupStatusResponse;
  onAuthenticated: (actor: ActorInfoResponse) => void;
  onRefreshStatus: () => void;
}

export function AuthScreen({
  setupStatus,
  onAuthenticated,
  onRefreshStatus,
}: AuthScreenProps) {
  const isSetupMode = !setupStatus.initialized;

  const [username, setUsername] = useState(isSetupMode ? "admin" : "");
  const [displayName, setDisplayName] = useState("Admin");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setPassword("");
    setConfirmPassword("");
    setError(null);
  }, [isSetupMode]);

  const policy = checkPasswordPolicy(password);

  const handleSetup = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    if (!setupStatus.setup_allowed) {
      setError("当前访问来源不允许初始化，请在本机 127.0.0.1 直连打开客户端进行首次初始化。");
      return;
    }
    if (!username.trim() || !/^[A-Za-z0-9_.-]{2,64}$/.test(username.trim())) {
      setError("用户名须为 2–64 位字母、数字或 . _ - 字符");
      return;
    }
    if (!displayName.trim()) {
      setError("请输入显示名称");
      return;
    }
    if (!policy.valid) {
      setError("密码不符合强度要求：至少 12 位，且包含大小写字母、数字、特殊字符中的至少 3 类");
      return;
    }
    if (password !== confirmPassword) {
      setError("两次输入的密码不一致");
      return;
    }

    setBusy(true);
    try {
      const actor = await authApi.setup({
        username: username.trim(),
        display_name: displayName.trim(),
        password,
      });
      setPassword("");
      setConfirmPassword("");
      onAuthenticated(actor);
    } catch (err) {
      if (err instanceof ApiError && err.code === "ALREADY_INITIALIZED") {
        onRefreshStatus();
      }
      setError(err instanceof Error ? err.message : "初始化失败");
    } finally {
      setBusy(false);
    }
  };

  const handleLogin = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    if (!username.trim() || !password) {
      setError("请输入用户名和密码");
      return;
    }

    setBusy(true);
    try {
      const actor = await authApi.login({
        username: username.trim(),
        password,
      });
      setPassword("");
      onAuthenticated(actor);
    } catch (err) {
      if (err instanceof ApiError && err.status === 429) {
        const wait = err.retryAfter ? `（约 ${err.retryAfter} 秒后可重试）` : "";
        setError(`${err.message}${wait}`);
      } else {
        setError(err instanceof Error ? err.message : "登录失败");
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="tm-auth-wrap">
      <div className="tm-auth-card">
        <div className="tm-auth-logo">
          <div className="tm-brand-icon" style={{ width: 38, height: 38 }}>
            <IconBook size={20} />
          </div>
          <div>
            <h1 className="tm-auth-title">论文管理系统</h1>
            <p className="tm-auth-subtitle">
              {isSetupMode ? "首次启动初始化 · 创建本地管理员账号" : "本地文献库与研究工作区"}
            </p>
          </div>
        </div>

        {isSetupMode ? (
          <>
            {!setupStatus.setup_allowed && (
              <div className="tm-warning-banner" style={{ marginBottom: 14 }}>
                <IconAlertTriangle size={18} style={{ flexShrink: 0 }} />
                <div>
                  安全策略：首次初始化仅允许从本机 <strong>127.0.0.1</strong> 直连执行，
                  禁止经由代理或远程通道初始化。
                </div>
              </div>
            )}

            <form onSubmit={handleSetup} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              <div className="tm-field">
                <label className="tm-label" htmlFor="setup-username">
                  管理员用户名
                </label>
                <input
                  id="setup-username"
                  className="tm-input"
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  placeholder="仅限字母、数字、._-"
                  autoComplete="username"
                  required
                />
              </div>

              <div className="tm-field">
                <label className="tm-label" htmlFor="setup-display-name">
                  显示名称
                </label>
                <input
                  id="setup-display-name"
                  className="tm-input"
                  value={displayName}
                  onChange={(e) => setDisplayName(e.target.value)}
                  placeholder="例如：Admin"
                  required
                />
              </div>

              <div className="tm-field">
                <label className="tm-label" htmlFor="setup-password">
                  高强度密码（无预设默认密码）
                </label>
                <input
                  id="setup-password"
                  type="password"
                  className="tm-input"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="至少 12 位，含 3 类及以上字符"
                  autoComplete="new-password"
                  required
                />
              </div>

              <div className="tm-pw-rules" aria-live="polite">
                <span className={policy.lengthOk ? "tm-pw-rule-ok" : "tm-pw-rule-no"}>
                  {policy.lengthOk ? "✓" : "○"} 长度 ≥ 12 位
                </span>
                <span className={policy.classesCount >= 3 ? "tm-pw-rule-ok" : "tm-pw-rule-no"}>
                  {policy.classesCount >= 3 ? "✓" : "○"} 字符类别 {policy.classesCount}/3+
                </span>
                <span className={policy.hasUpper ? "tm-pw-rule-ok" : "tm-pw-rule-no"}>
                  {policy.hasUpper ? "✓" : "○"} 大写字母 (A-Z)
                </span>
                <span className={policy.hasLower ? "tm-pw-rule-ok" : "tm-pw-rule-no"}>
                  {policy.hasLower ? "✓" : "○"} 小写字母 (a-z)
                </span>
                <span className={policy.hasDigit ? "tm-pw-rule-ok" : "tm-pw-rule-no"}>
                  {policy.hasDigit ? "✓" : "○"} 数字 (0-9)
                </span>
                <span className={policy.hasSpecial ? "tm-pw-rule-ok" : "tm-pw-rule-no"}>
                  {policy.hasSpecial ? "✓" : "○"} 特殊字符 (!@#$…)
                </span>
              </div>

              <div className="tm-field">
                <label className="tm-label" htmlFor="setup-confirm">
                  确认密码
                </label>
                <input
                  id="setup-confirm"
                  type="password"
                  className="tm-input"
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  placeholder="再次输入密码"
                  autoComplete="new-password"
                  required
                />
              </div>

              {error && <div className="tm-alert tm-alert-error">{error}</div>}

              <button
                type="submit"
                className="tm-btn tm-btn-primary"
                style={{ height: 36, marginTop: 4 }}
                disabled={busy || !setupStatus.setup_allowed}
              >
                <IconShield size={15} />
                {busy ? "正在创建管理员账号…" : "完成初始化并进入文献库"}
              </button>
            </form>
          </>
        ) : (
          <form onSubmit={handleLogin} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <div className="tm-field">
              <label className="tm-label" htmlFor="login-username">
                用户名
              </label>
              <input
                id="login-username"
                className="tm-input"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                placeholder="请输入管理员用户名"
                autoComplete="username"
                autoFocus
                required
              />
            </div>

            <div className="tm-field">
              <label className="tm-label" htmlFor="login-password">
                密码
              </label>
              <input
                id="login-password"
                type="password"
                className="tm-input"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="请输入登录密码"
                autoComplete="current-password"
                required
              />
            </div>

            {error && <div className="tm-alert tm-alert-error">{error}</div>}

            <button
              type="submit"
              className="tm-btn tm-btn-primary"
              style={{ height: 36, marginTop: 4 }}
              disabled={busy}
            >
              <IconLock size={15} />
              {busy ? "正在验证身份…" : "登录"}
            </button>
          </form>
        )}

        <div
          className="tm-help"
          style={{
            marginTop: 18,
            paddingTop: 12,
            borderTop: "1px solid var(--border-subtle)",
            display: "flex",
            justifyContent: "space-between",
          }}
        >
          <span>仅本机 127.0.0.1 服务</span>
          <span>HttpOnly Cookie + CSRF 保护</span>
        </div>
      </div>
    </div>
  );
}
