import { LoaderCircle, RefreshCw, ShieldAlert } from "lucide-react";
import { useQueryClient } from "@tanstack/react-query";
import toast from "react-hot-toast";

import { logout } from "./api/auth";
import DashboardLayout from "./layouts/DashboardLayout";
import DashboardPage from "./pages/DashboardPage";
import LoginPage from "./pages/LoginPage";
import { useAuth } from "./hooks/useAuth";
import "./App.css";

function AuthLoadingScreen() {
  return (
    <main className="auth-screen">
      <div className="auth-loading">
        <div className="auth-brand-icon">
          <LoaderCircle size={23} className="status-spinner" />
        </div>
        <h2>Connecting to RepoMind</h2>
        <p>Checking your authentication session...</p>
      </div>
    </main>
  );
}

function AuthErrorScreen({
  message,
  onRetry,
  isRetrying,
}: {
  message: string;
  onRetry: () => void;
  isRetrying: boolean;
}) {
  return (
    <main className="auth-screen">
      <section className="auth-error-card">
        <div className="auth-brand-icon auth-error-icon">
          <ShieldAlert size={23} />
        </div>
        <h2>Unable to verify your session</h2>
        <p>{message}</p>
        <button
          className="auth-github-button"
          type="button"
          onClick={onRetry}
          disabled={isRetrying}
        >
          <RefreshCw
            size={17}
            className={isRetrying ? "status-spinner" : ""}
          />
          Try again
        </button>
      </section>
    </main>
  );
}

export default function App() {
  const queryClient = useQueryClient();
  const {
    data: user,
    isPending,
    isError,
    error,
    refetch,
    isFetching,
  } = useAuth();

  const handleLogout = async () => {
    try {
      await logout();
      queryClient.clear();
      window.location.replace("/");
    } catch {
      toast.error("Unable to sign out. Please try again.");
    }
  };

  if (isPending) {
    return <AuthLoadingScreen />;
  }

  if (isError) {
    return (
      <AuthErrorScreen
        message={
          error instanceof Error
            ? error.message
            : "The backend could not verify your session."
        }
        onRetry={() => void refetch()}
        isRetrying={isFetching}
      />
    );
  }

  if (!user) {
    return <LoginPage />;
  }

  return (
    <DashboardLayout user={user} onLogout={() => void handleLogout()}>
      <DashboardPage />
    </DashboardLayout>
  );
}
