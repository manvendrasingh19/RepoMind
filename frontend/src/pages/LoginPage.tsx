import { Code2, GitBranch, ShieldCheck, Sparkles } from "lucide-react";
import { startGitHubLogin } from "../api/auth";

const authErrorMessages: Record<string, string> = {
  github_denied: "GitHub authorization was declined. You can try again.",
  invalid_callback: "The GitHub callback was incomplete. Please try again.",
  invalid_state: "The security verification expired or failed. Please try again.",
  authentication_failed: "GitHub authentication failed. Please try again.",
};

export default function LoginPage() {
  const errorCode = new URLSearchParams(window.location.search).get(
    "auth_error",
  );

  const errorMessage = errorCode
    ? authErrorMessages[errorCode] ??
      "Something went wrong during GitHub authentication."
    : null;

  return (
    <main className="auth-screen">
      <div className="auth-background-glow auth-glow-one" />
      <div className="auth-background-glow auth-glow-two" />

      <section className="auth-card">
        <div className="auth-brand">
          <div className="auth-brand-icon">
            <GitBranch size={22} />
          </div>
          <span>RepoMind<span className="auth-brand-dot">.</span></span>
        </div>

        <div className="auth-content">
          <div className="auth-eyebrow">
            <Sparkles size={14} />
            INTELLIGENCE FOR YOUR CODEBASE
          </div>

          <h1>
            Understand your code.
            <span> Build with clarity.</span>
          </h1>

          <p className="auth-description">
            Connect your GitHub account to explore repository architecture,
            understand dependencies, and discover how your codebase works.
          </p>

          {errorMessage && (
            <div className="auth-error-message" role="alert">
              {errorMessage}
            </div>
          )}

          <button
            className="auth-github-button"
            type="button"
            onClick={startGitHubLogin}
          >
            <Code2 size={19} />
            Continue with GitHub
          </button>

          <div className="auth-security-note">
            <ShieldCheck size={15} />
            <span>Secure authentication through GitHub OAuth</span>
          </div>
        </div>

        <div className="auth-card-footer">
          <span>RepoMind © 2026</span>
          <span>Built for developers, by developers.</span>
        </div>
      </section>
    </main>
  );
}
