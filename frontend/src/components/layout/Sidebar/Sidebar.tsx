import { Link, useLocation } from 'react-router-dom';
import { Tooltip } from 'antd';
import logoMark from '../../../assets/logo-mark.png';
import type { LLMStatusResponse } from '../../../types/invoice';
import styles from './Sidebar.module.css';

interface SidebarProps {
  llmStatus: LLMStatusResponse | null;
  pendingAlertCount: number;
  reimbursementSetCount: number;
  onOpenLLMConfig: () => void;
}

const ICONS = {
  ledger: (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8">
      <rect x="3" y="4" width="18" height="16" rx="2" />
      <path d="M3 10h18M9 20V10" />
    </svg>
  ),
  task: (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8">
      <path d="M9 11l3 3L22 4" />
      <path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11" />
    </svg>
  ),
  upload: (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8">
      <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
      <polyline points="17 8 12 3 7 8" />
      <line x1="12" y1="3" x2="12" y2="15" />
    </svg>
  ),
  sets: (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8">
      <path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z" />
    </svg>
  ),
  settings: (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8">
      <circle cx="12" cy="12" r="3" />
      <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.26.6.85 1 1.51 1H21a2 2 0 1 1 0 4h-.09c-.66 0-1.25.4-1.51 1z" />
    </svg>
  ),
};

export default function Sidebar({
  llmStatus,
  pendingAlertCount,
  reimbursementSetCount,
  onOpenLLMConfig,
}: SidebarProps) {
  const location = useLocation();

  const isWorkbenchActive =
    location.pathname === '/' || location.pathname.startsWith('/invoices/');
  const isTasksActive = location.pathname.startsWith('/tasks');
  const isUploadActive = location.pathname.startsWith('/upload');
  const isSetsActive = location.pathname.startsWith('/reimbursement-sets');

  const engineOnline = Boolean(llmStatus?.is_configured);

  return (
    <aside className={styles.sidebar} aria-label="主导航栏">
      <Link to="/" className={styles.brand} title="道至 · 票据台账">
        <img className={styles.brandMark} src={logoMark} alt="道至" width={30} height={30} />
        <span className={styles.brandText}>
          <strong>道至 · 票据台账</strong>
          <small>FINANCE WORKBENCH</small>
        </span>
      </Link>

      <nav className={styles.mainNav} aria-label="主导航">
        <div className={styles.navGroup}>业务</div>

        <Tooltip title="台账工作台" placement="right">
          <Link
            to="/"
            className={`${styles.navLink} ${isWorkbenchActive ? styles.active : ''}`}
            data-testid="nav-workbench"
          >
            <span className={styles.navIcon}>{ICONS.ledger}</span>
            <span className={styles.navText}>台账工作台</span>
            {pendingAlertCount > 0 && (
              <span className={`${styles.navBadge} tabular`}>{pendingAlertCount}</span>
            )}
          </Link>
        </Tooltip>

        <Tooltip title="报销任务" placement="right">
          <Link
            to="/tasks"
            className={`${styles.navLink} ${isTasksActive ? styles.active : ''}`}
            data-testid="nav-tasks"
          >
            <span className={styles.navIcon}>{ICONS.task}</span>
            <span className={styles.navText}>报销任务</span>
          </Link>
        </Tooltip>

        <Tooltip title="上传与解析" placement="right">
          <Link
            to="/upload"
            className={`${styles.navLink} ${isUploadActive ? styles.active : ''}`}
            data-testid="nav-upload"
          >
            <span className={styles.navIcon}>{ICONS.upload}</span>
            <span className={styles.navText}>上传与解析</span>
          </Link>
        </Tooltip>

        <Tooltip title="报销集" placement="right">
          <Link
            to="/reimbursement-sets"
            className={`${styles.navLink} ${isSetsActive ? styles.active : ''}`}
            data-testid="nav-reimbursement-sets"
          >
            <span className={styles.navIcon}>{ICONS.sets}</span>
            <span className={styles.navText}>报销集</span>
            {reimbursementSetCount > 0 && (
              <span className={`${styles.navBadge} ${styles.neutral} tabular`}>
                {reimbursementSetCount}
              </span>
            )}
          </Link>
        </Tooltip>

        <div className={styles.navGroup}>系统</div>

        <Tooltip title="引擎与设置" placement="right">
          <button
            type="button"
            className={styles.navLink}
            onClick={onOpenLLMConfig}
            data-testid="nav-settings"
          >
            <span className={styles.navIcon}>{ICONS.settings}</span>
            <span className={styles.navText}>引擎与设置</span>
          </button>
        </Tooltip>
      </nav>

      <div className={styles.account}>
        <span className={styles.accountAvatar} aria-hidden="true">
          道
        </span>
        <span className={styles.accountText}>
          <strong title="本地部署管理员">管理员</strong>
          <small>{engineOnline ? '识别引擎已接入' : '本地离线模式'}</small>
        </span>
        <button
          type="button"
          className={styles.accountBtn}
          onClick={onOpenLLMConfig}
          title="引擎与设置"
          aria-label="引擎与设置"
          data-testid="engine-status-pill"
        >
          <span className={`${styles.dot} ${engineOnline ? styles.dotOk : styles.dotIdle}`} />
        </button>
      </div>
    </aside>
  );
}
