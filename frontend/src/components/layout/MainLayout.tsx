import { ReactNode, useEffect, useMemo, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import Sidebar from './Sidebar';
import type { LLMStatusResponse } from '../../types/invoice';
import styles from './MainLayout.module.css';

interface MainLayoutProps {
  children: ReactNode;
  llmStatus: LLMStatusResponse | null;
  pendingAlertCount: number;
  reimbursementSetCount: number;
  onOpenLLMConfig: () => void;
}

interface WorkspaceTab {
  path: string;
  title: string;
}

const MAX_TABS = 8;

function titleForPath(pathname: string): string | null {
  if (pathname === '/') return '台账工作台';
  if (pathname.startsWith('/upload')) return '上传与解析';
  if (pathname.startsWith('/reimbursement-sets')) return '报销集';
  if (pathname.startsWith('/invoices/')) {
    const id = pathname.split('/').filter(Boolean).pop();
    return id ? `票据详情 #${id}` : '票据详情';
  }
  // Unknown paths fall through to the catch-all redirect; no tab for them.
  return null;
}

export default function MainLayout({
  children,
  llmStatus,
  pendingAlertCount,
  reimbursementSetCount,
  onOpenLLMConfig,
}: MainLayoutProps) {
  const location = useLocation();
  const navigate = useNavigate();
  const [tabs, setTabs] = useState<WorkspaceTab[]>([
    { path: '/', title: titleForPath('/') ?? '台账工作台' },
  ]);

  const activePath = location.pathname;

  // Every visited page becomes a workspace tab, like 道至's 报价系统 shell.
  useEffect(() => {
    setTabs((prev) => {
      if (prev.some((tab) => tab.path === activePath)) return prev;
      const title = titleForPath(activePath);
      if (!title) return prev;
      const next = [...prev, { path: activePath, title }];
      if (next.length > MAX_TABS) {
        const overflow = next.length - MAX_TABS;
        return next.slice(overflow);
      }
      return next;
    });
  }, [activePath]);

  const closeTab = (path: string) => {
    setTabs((prev) => {
      if (prev.length <= 1) return prev;
      const idx = prev.findIndex((tab) => tab.path === path);
      const next = prev.filter((tab) => tab.path !== path);
      if (path === activePath) {
        const fallback = next[Math.max(0, idx - 1)] ?? next[0];
        navigate(fallback.path);
      }
      return next;
    });
  };

  const engineLabel = useMemo(() => {
    if (!llmStatus?.is_configured) {
      return { text: '本地离线识别', ok: true };
    }
    const provider = llmStatus.active_provider_display || llmStatus.active_provider || '云端模型';
    return { text: `${provider} 已连接`, ok: true };
  }, [llmStatus]);

  return (
    <div className={styles.app}>
      <Sidebar
        llmStatus={llmStatus}
        pendingAlertCount={pendingAlertCount}
        reimbursementSetCount={reimbursementSetCount}
        onOpenLLMConfig={onOpenLLMConfig}
      />

      <div className={styles.workspace}>
        <header className={styles.topbar}>
          <span className={styles.topbarLabel}>{titleForPath(activePath) ?? ''}</span>
          <div className={styles.statusline}>
            <span className={styles.statusChip}>
              <span className={`${styles.dot} ${engineLabel.ok ? styles.dotOk : ''}`} />
              {engineLabel.text}
            </span>
            <button
              type="button"
              className={styles.topbarHelp}
              onClick={onOpenLLMConfig}
              title="引擎与设置"
              aria-label="引擎与设置"
            >
              ?
            </button>
          </div>
        </header>

        <nav className={styles.tabbar} aria-label="已打开的页面">
          {tabs.map((tab) => (
            <span
              key={tab.path}
              className={`${styles.tab} ${tab.path === activePath ? styles.tabActive : ''}`}
            >
              <button
                type="button"
                className={styles.tabLabel}
                onClick={() => navigate(tab.path)}
                aria-current={tab.path === activePath ? 'page' : undefined}
              >
                {tab.title}
              </button>
              {tabs.length > 1 && (
                <button
                  type="button"
                  className={styles.tabClose}
                  onClick={() => closeTab(tab.path)}
                  aria-label={`关闭${tab.title}`}
                >
                  ×
                </button>
              )}
            </span>
          ))}
        </nav>

        <main className={styles.content}>{children}</main>
      </div>
    </div>
  );
}
