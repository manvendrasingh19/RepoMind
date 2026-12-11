import { useState } from "react";
import {
  Search,
  Bell,
  Plus,
  Command,
  ChevronDown,
  LogOut,
} from "lucide-react";

import type { CurrentUser } from "../../types/auth";

interface TopbarProps {
  pageTitle: string;
  user: CurrentUser;
  onConnectRepository: () => void;
  onLogout: () => void;
}

export default function Topbar({
  pageTitle,
  user,
  onConnectRepository,
  onLogout,
}: TopbarProps) {
  const [profileOpen, setProfileOpen] = useState(false);

  return (
    <header className="topbar">
      <div className="breadcrumb">
        <span>Workspace</span>
        <span className="breadcrumb-divider">/</span>
        <strong>{pageTitle}</strong>
      </div>

      <div className="topbar-actions">
        <button className="search-button" type="button">
          <Search size={16} />
          <span>Search anything...</span>
          <kbd><Command size={11} /> K</kbd>
        </button>

        <button
          className="icon-button notification-button"
          type="button"
          aria-label="Notifications"
        >
          <Bell size={19} />
          <span className="notification-dot" />
        </button>

        <div className="topbar-divider" />

        <div className="user-menu-wrapper">
          <button
            className="user-profile"
            type="button"
            onClick={() => setProfileOpen((open) => !open)}
            aria-expanded={profileOpen}
            aria-label="Account menu"
          >
            {user.avatar_url ? (
              <img
                className="user-avatar user-avatar-image"
                src={user.avatar_url}
                alt={`${user.username}'s profile`}
              />
            ) : (
              <div className="user-avatar">
                {user.username.charAt(0).toUpperCase()}
              </div>
            )}
            <span className="user-name">{user.username}</span>
            <ChevronDown size={14} />
          </button>

          {profileOpen && (
            <div className="profile-dropdown">
              <div className="profile-dropdown-user">
                <strong>{user.username}</strong>
                <span>{user.email || "GitHub account"}</span>
              </div>

              <button
                type="button"
                className="profile-logout-button"
                onClick={() => {
                  setProfileOpen(false);
                  onLogout();
                }}
              >
                <LogOut size={16} />
                Sign out
              </button>
            </div>
          )}
        </div>

        <button
          className="primary-button topbar-connect"
          onClick={onConnectRepository}
          type="button"
        >
          <Plus size={17} />
          Connect repository
        </button>
      </div>
    </header>
  );
}
