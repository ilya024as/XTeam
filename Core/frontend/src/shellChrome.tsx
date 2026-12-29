import { useState } from 'react';

import type { Capability, Mission, RuntimeHealth } from './api';
import type { View } from './App';
import { Icon, type IconName } from './Icon';
import { formatDate, missionState, shorten } from './presentation';
import { BrandMark, NoticeBanner, ShizukuBadge, type Notice } from './shell';

type NavItem = { id: View; label: string; icon: IconName };
type NavGroup = { label: string; ids: View[] };

export function NoticeOutlet({
  notice,
  onClose,
  aboveComposer = false,
}: {
  notice: Notice | null;
  onClose: () => void;
  /**
   * The assistant view owns the bottom of the screen with its composer, so a
   * bottom toast lands on top of the send button. On that view the toast is
   * lifted above the composer instead (see styles.css).
   */
  aboveComposer?: boolean;
}) {
  return (
    <GlobalNotice
      notice={notice}
      onClose={onClose}
      aboveComposer={aboveComposer}
    />
  );
}

function GlobalNotice({
  notice,
  onClose,
  aboveComposer,
}: {
  notice: Notice | null;
  onClose: () => void;
  aboveComposer: boolean;
}) {
  if (!notice) return null;
  return (
    <div
      className={`global-notice-wrap${
        aboveComposer ? ' global-notice-wrap-lifted' : ''
      }`}
    >
      <NoticeBanner notice={notice} onClose={onClose} />
    </div>
  );
}

export function SidebarMissions({
  missions,
  activeMissionId,
  onSelect,
  onNewMission,
  onViewAll,
}: {
  missions: Mission[];
  activeMissionId: string | null;
  onSelect: (mission: Mission) => void;
  onNewMission: () => void;
  onViewAll: () => void;
}) {
  const recent = missions.slice(0, 6);
  return (
    <div className="sidebar-sessions">
      <div className="sidebar-sessions-head">
        <span className="sidebar-sessions-label">ماموریت‌ها</span>
        {missions.length > 0 && (
          <span className="sidebar-sessions-head-right">
            <span className="nav-count">{Math.min(missions.length, 99)}</span>
          </span>
        )}
      </div>
      <div className="sidebar-sessions-list">
        {recent.length === 0 ? (
          <div className="sidebar-sessions-empty">
            <Icon name="clock" size={15} />
            <span>هنوز ماموریتی ندارید</span>
          </div>
        ) : (
          recent.map((mission) => {
            const status = missionState(mission.status);
            return (
              <button
                key={mission.id}
                type="button"
                className={`sidebar-mission-item${
                  mission.id === activeMissionId
                    ? ' sidebar-mission-active'
                    : ''
                }`}
                onClick={() => onSelect(mission)}
                title={mission.title || mission.intent}
              >
                <span className={`mini-state mini-state-${status.tone}`} />
                <span className="sidebar-mission-body">
                  <strong>
                    {shorten(mission.title || mission.intent, 34)}
                  </strong>
                  <small>{formatDate(mission.updated_at)}</small>
                </span>
              </button>
            );
          })
        )}
      </div>
      <div className="sidebar-sessions-foot">
        <button
          type="button"
          className="sidebar-new-mission"
          onClick={onNewMission}
        >
          <Icon name="plus" size={14} />
          <span>جدید</span>
        </button>
        {missions.length > recent.length && (
          <button
            type="button"
            className="sidebar-view-all"
            onClick={onViewAll}
          >
            <span>مشاهدهٔ همه</span>
            <Icon name="chevron" size={14} />
          </button>
        )}
      </div>
    </div>
  );
}

export function MobileSidebarDrawer({
  open,
  onClose,
  section,
  onNavigate,
  missions,
  activeMissionId,
  onSelectMission,
  onNewMission,
  health,
  capabilities,
  version,
  runtimeMeta,
  approvalWaiting,
  mobileNavItems,
  navItems,
  navGroups,
}: {
  open: boolean;
  onClose: () => void;
  section: View;
  onNavigate: (section: View) => void;
  missions: Mission[];
  activeMissionId: string | null;
  onSelectMission: (mission: Mission) => void;
  onNewMission: () => void;
  health: RuntimeHealth | null;
  capabilities: Capability[];
  version: string;
  runtimeMeta?: string;
  /** The chat holds a pending decision the owner has not answered yet. */
  approvalWaiting: boolean;
  mobileNavItems: NavItem[];
  navItems: NavItem[];
  navGroups: NavGroup[];
}) {
  const [query, setQuery] = useState('');
  if (!open) return null;
  const needle = query.trim();
  return (
    <div
      className="mobile-drawer-wrap"
      role="dialog"
      aria-modal="true"
      aria-label="منوی ناوبری"
    >
      <button
        type="button"
        className="mobile-drawer-backdrop"
        onClick={onClose}
        aria-label="بستن منو"
      />
      <div className="mobile-drawer">
        <div className="mobile-drawer-head">
          <BrandMark />
          <button
            type="button"
            className="icon-button"
            onClick={onClose}
            aria-label="بستن منو"
          >
            <Icon name="close" size={18} />
          </button>
        </div>
        <label className="drawer-search">
          <Icon name="search" size={16} />
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="جستجوی بخش…"
            aria-label="جستجوی بخش"
          />
        </label>
        <nav className="mobile-drawer-nav">
          <div className="drawer-nav-group">
            <div className="sidebar-section-label">دسترسی سریع</div>
            {mobileNavItems.map((item) => (
              <button
                key={`quick-${item.id}`}
                type="button"
                className={`mobile-drawer-nav-item${
                  section === item.id ? ' mobile-drawer-nav-active' : ''
                }`}
                onClick={() => {
                  onNavigate(item.id);
                  onClose();
                }}
                aria-current={section === item.id ? 'page' : undefined}
              >
                <span className="nav-icon">
                  <Icon name={item.icon} size={19} />
                </span>
                <span>{item.label}</span>
                {item.id === 'assistant' && approvalWaiting && (
                  <span className="nav-attention" aria-hidden="true" />
                )}
              </button>
            ))}
          </div>
          {navGroups.map((group) => {
            const items = group.ids
              .map((id) => navItems.find((entry) => entry.id === id))
              .filter((entry): entry is NonNullable<typeof entry> => Boolean(entry))
              .filter((entry) => !needle || entry.label.includes(needle));
            if (items.length === 0) return null;
            return (
              <div className="drawer-nav-group" key={group.label}>
                <div className="sidebar-section-label">{group.label}</div>
                {items.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    className={`mobile-drawer-nav-item${
                      section === item.id ? ' mobile-drawer-nav-active' : ''
                    }`}
                    onClick={() => {
                      onNavigate(item.id);
                      onClose();
                    }}
                    aria-current={section === item.id ? 'page' : undefined}
                  >
                    <span className="nav-icon">
                      <Icon name={item.icon} size={19} />
                    </span>
                    <span>{item.label}</span>
                    {item.id === 'missions' && missions.length > 0 && (
                      <span className="nav-count">{Math.min(missions.length, 99)}</span>
                    )}
                  </button>
                ))}
              </div>
            );
          })}
        </nav>
        <SidebarMissions
          missions={missions}
          activeMissionId={activeMissionId}
          onSelect={(mission) => {
            onSelectMission(mission);
            onClose();
          }}
          onNewMission={() => {
            onNewMission();
            onClose();
          }}
          onViewAll={() => {
            onNavigate('missions');
            onClose();
          }}
        />
        <div className="sidebar-bottom mobile-drawer-bottom">
          <div className="sidebar-runtime-card">
            <span className="runtime-card-symbol">
              <Icon name="server" size={17} />
            </span>
            <div>
              <strong>هستهٔ محلی</strong>
              <small>
                {health?.status === 'ok'
                  ? runtimeMeta
                    ? `API پاسخ می‌دهد · ${runtimeMeta}`
                    : 'API پاسخ می‌دهد'
                  : health?.status === 'degraded'
                    ? 'API مختل است'
                    : 'اتصال برقرار نشده'}
              </small>
              <ShizukuBadge capabilities={capabilities} />
            </div>
            <span
              className={`sidebar-runtime-dot${
                health?.status === 'ok' ? ' dot-good' : ''
              }`}
            />
          </div>
          <div className="sidebar-version">XGPT OS · {version}</div>
        </div>
      </div>
    </div>
  );
}
