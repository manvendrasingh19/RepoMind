import { lazy, Suspense, useCallback, useState } from "react";

import Sidebar, {
  type WorkspacePage,
} from "../components/layout/Sidebar";

import Topbar from "../components/layout/Topbar";
import GitHubRepositoryModal from "../components/repositories/GitHubRepositoryModal";
import type { CurrentUser } from "../types/auth";

const ArchitecturePage = lazy(
  () => import("../pages/ArchitecturePage"),
);

const AssistantPage = lazy(
  () => import("../pages/AssistantPage"),
);

interface DashboardLayoutProps {
  children: React.ReactNode;
  user: CurrentUser;
  onLogout: () => void;
}

export default function DashboardLayout({
  children,
  user,
  onLogout,
}: DashboardLayoutProps) {
  const [collapsed, setCollapsed] = useState(false);
  const [connectModalOpen, setConnectModalOpen] = useState(false);
  const [activePage, setActivePage] =
    useState<WorkspacePage>("overview");

  const openConnectModal = useCallback(() => {
    setConnectModalOpen(true);
  }, []);

  const closeConnectModal = useCallback(() => {
    setConnectModalOpen(false);
  }, []);

  return (
    <div className="app-shell">
      <Sidebar
        collapsed={collapsed}
        onToggle={() => setCollapsed((value) => !value)}
        activePage={activePage}
        onNavigate={setActivePage}
      />

      <main className="main-area">
        <Topbar
          user={user}
          pageTitle={
            activePage === "architecture"
              ? "Architecture"
              : activePage === "assistant"
                ? "AI Assistant"
                : "Overview"
          }
          onConnectRepository={openConnectModal}
          onLogout={onLogout}
        />

        <div className="page-container">
          {activePage === "architecture" ? (
            <Suspense
              fallback={
                <div className="architecture-page-state">
                  Loading Architecture Explorer...
                </div>
              }
            >
              <ArchitecturePage />
            </Suspense>
          ) : activePage === "assistant" ? (
            <Suspense
              fallback={
                <div className="architecture-page-state">
                  Loading RepoMind Assistant...
                </div>
              }
            >
              <AssistantPage />
            </Suspense>
          ) : (
            children
          )}
        </div>
      </main>

      <GitHubRepositoryModal
        isOpen={connectModalOpen}
        onClose={closeConnectModal}
      />
    </div>
  );
}
