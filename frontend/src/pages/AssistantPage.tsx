import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import axios from "axios";
import {
  useState,
  type FormEvent,
  type KeyboardEvent,
} from "react";
import {
  AlertCircle,
  Bot,
  CheckCircle2,
  Clock3,
  FileCode2,
  LoaderCircle,
  MessageSquare,
  MessageSquarePlus,
  Send,
  Sparkles,
  UserRound,
} from "lucide-react";

import { useRepositories } from "../hooks/useRepositories";
import {
  useAssistantConversations,
  useAssistantMessages,
  useSendAssistantMessage,
} from "../hooks/useAssistant";

import type {
  AssistantCitation,
  AssistantConversation,
  AssistantMessage,
} from "../types/assistant";
import type { Repository } from "../types/repository";

import "./AssistantPage.css";

interface ActiveConversation {
  repositoryId: string;
  id: string;
}

const suggestedQuestions = [
  "Explain the repository indexing pipeline.",
  "Where is authentication handled?",
  "How are dependencies extracted?",
];

function getApiError(error: unknown): string {
  if (axios.isAxiosError<{ detail?: unknown }>(error)) {
    const detail = error.response?.data?.detail;

    if (typeof detail === "string") {
      return detail;
    }

    if (error.response?.status === 401) {
      return "Your session has expired. Please sign in again.";
    }

    if (error.response?.status === 503) {
      return "The AI service is temporarily unavailable. Check that Ollama is running.";
    }
  }

  return error instanceof Error
    ? error.message
    : "Something went wrong. Please try again.";
}

function formatTime(value: string): string {
  const date = new Date(value);

  if (Number.isNaN(date.getTime())) {
    return "";
  }

  return date.toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
  });
}

function formatDate(value: string): string {
  const date = new Date(value);

  if (Number.isNaN(date.getTime())) {
    return "";
  }

  return date.toLocaleDateString([], {
    month: "short",
    day: "numeric",
  });
}

function CitationCard({
  citation,
}: {
  citation: AssistantCitation;
}) {
  return (
    <div className="assistant-citation">
      <div className="assistant-citation-icon">
        <FileCode2 size={16} />
      </div>

      <div className="assistant-citation-details">
        <strong>{citation.file_path}</strong>

        <span>
          Lines {citation.start_line}–{citation.end_line}
        </span>

        {citation.qualified_name && (
          <small>{citation.qualified_name}</small>
        )}
      </div>

      <span className="assistant-citation-label">Source</span>
    </div>
  );
}

function MessageBubble({
  message,
}: {
  message: AssistantMessage;
}) {
  const isUser = message.role === "user";

  return (
    <article
      className={`assistant-message-row ${
        isUser ? "assistant-message-user" : "assistant-message-ai"
      }`}
    >
      <div className="assistant-message-avatar">
        {isUser ? <UserRound size={17} /> : <Bot size={18} />}
      </div>

      <div className="assistant-message-body">
        <div className="assistant-message-heading">
          <strong>{isUser ? "You" : "RepoMind"}</strong>
          <time>{formatTime(message.created_at)}</time>
        </div>

        <div className="assistant-message-content">
          <ReactMarkdown remarkPlugins={[remarkGfm]}>
            {message.content}
          </ReactMarkdown>
        </div>

        {!isUser && message.citations.length > 0 && (
          <div className="assistant-citations">
            <div className="assistant-citations-heading">
              <FileCode2 size={14} />
              <span>Retrieved source references</span>
            </div>

            {message.citations.map((citation, index) => (
              <CitationCard
                key={`${citation.file_id}-${citation.start_line}-${index}`}
                citation={citation}
              />
            ))}
          </div>
        )}
      </div>
    </article>
  );
}

function ConversationItem({
  conversation,
  active,
  onClick,
}: {
  conversation: AssistantConversation;
  active: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      className={`assistant-conversation-item ${
        active ? "active" : ""
      }`}
      onClick={onClick}
      aria-current={active ? "page" : undefined}
    >
      <MessageSquare size={16} />

      <span className="assistant-conversation-text">
        <strong>{conversation.title || "New conversation"}</strong>
        <small>{formatDate(conversation.updated_at)}</small>
      </span>
    </button>
  );
}

export default function AssistantPage() {
  const {
    data: repositories = [],
    isPending: repositoriesPending,
    isError: repositoriesError,
  } = useRepositories();

  const [repositoryId, setRepositoryId] = useState("");
  const [activeConversation, setActiveConversation] =
    useState<ActiveConversation | null>(null);

  const [draft, setDraft] = useState("");
  const [submitError, setSubmitError] = useState<string | null>(null);

  const effectiveRepositoryId = repositories.some(
    (repository) => repository.id === repositoryId,
  )
    ? repositoryId
    : (
        repositories.find(
          (repository) => repository.active_scan_id,
        ) ?? repositories[0]
      )?.id ?? "";

  const selectedRepository = repositories.find(
    (repository) => repository.id === effectiveRepositoryId,
  );

  // Conversation state is scoped to the repository that owns it.
  const selectedConversationId =
    activeConversation?.repositoryId === effectiveRepositoryId
      ? activeConversation.id
      : null;

  const {
    data: conversations = [],
    isPending: conversationsPending,
    isError: conversationsError,
    refetch: refetchConversations,
  } = useAssistantConversations(effectiveRepositoryId);

  const {
    data: messages = [],
    isPending: messagesPending,
    isError: messagesError,
    error: messagesErrorObject,
    refetch: refetchMessages,
  } = useAssistantMessages(
    effectiveRepositoryId,
    selectedConversationId,
  );

  const sendMessage = useSendAssistantMessage();

  const canChat = Boolean(selectedRepository?.active_scan_id);

  const visibleMessages = messages.filter(
    (message) => message.role !== "system",
  );

  const handleNewConversation = () => {
    setActiveConversation(null);
    setSubmitError(null);
    setDraft("");
  };

  const handleSelectConversation = (
    conversation: AssistantConversation,
  ) => {
    setActiveConversation({
      repositoryId: effectiveRepositoryId,
      id: conversation.id,
    });

    setSubmitError(null);
  };

  const handleRepositoryChange = (nextRepositoryId: string) => {
    setRepositoryId(nextRepositoryId);
    setActiveConversation(null);
    setSubmitError(null);
    setDraft("");
  };

  const submitMessage = async () => {
    const content = draft.trim();

    if (
      !content ||
      !effectiveRepositoryId ||
      !canChat ||
      sendMessage.isPending
    ) {
      return;
    }

    setSubmitError(null);
    setDraft("");

    try {
      const response = await sendMessage.mutateAsync({
        repositoryId: effectiveRepositoryId,
        message: content,
        ...(selectedConversationId
          ? { conversationId: selectedConversationId }
          : {}),
      });

      setActiveConversation({
        repositoryId: effectiveRepositoryId,
        id: response.conversation_id,
      });
    } catch (error) {
      setDraft(content);
      setSubmitError(getApiError(error));
    }
  };

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    void submitMessage();
  };

  const handleComposerKeyDown = (
    event: KeyboardEvent<HTMLTextAreaElement>,
  ) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void submitMessage();
    }
  };

  return (
    <div className="assistant-page">
      <section className="assistant-page-heading">
        <div>
          <div className="eyebrow">
            <Sparkles size={14} />
            SOURCE-GROUNDED CODE INTELLIGENCE
          </div>

          <h1>
            Repository Assistant<span>.</span>
          </h1>

          <p>
            Ask questions about your codebase and get answers grounded
            in your indexed source code.
          </p>
        </div>

        <div className="assistant-repository-picker">
          <label htmlFor="assistant-repository">
            Active repository
          </label>

          <select
            id="assistant-repository"
            value={effectiveRepositoryId}
            onChange={(event) =>
              handleRepositoryChange(event.target.value)
            }
            disabled={repositoriesPending || repositories.length === 0}
          >
            {repositories.length === 0 && (
              <option value="">No repositories available</option>
            )}

            {repositories.map((repository: Repository) => (
              <option key={repository.id} value={repository.id}>
                {repository.full_name}
              </option>
            ))}
          </select>
        </div>
      </section>

      {repositoriesError && (
        <div className="assistant-error-banner" role="alert">
          <AlertCircle size={17} />
          Unable to load your repositories. Refresh and try again.
        </div>
      )}

      <section className="assistant-workspace">
        <aside className="assistant-history-panel">
          <div className="assistant-history-heading">
            <div>
              <span>WORKSPACE</span>
              <h2>Conversations</h2>
            </div>

            <button
              type="button"
              className="assistant-new-chat"
              onClick={handleNewConversation}
              disabled={!effectiveRepositoryId || sendMessage.isPending}
              title="Start a new conversation"
              aria-label="Start a new conversation"
            >
              <MessageSquarePlus size={18} />
            </button>
          </div>

          <div className="assistant-history-list">
            {conversationsPending && (
              <div className="assistant-history-state">
                <LoaderCircle size={17} className="status-spinner" />
                Loading conversations...
              </div>
            )}

            {conversationsError && (
              <div className="assistant-history-state assistant-history-error">
                <span>Unable to load conversations.</span>
                <button
                  type="button"
                  onClick={() => void refetchConversations()}
                >
                  Retry
                </button>
              </div>
            )}

            {!conversationsPending &&
              !conversationsError &&
              conversations.length === 0 && (
                <div className="assistant-history-empty">
                  <MessageSquare size={23} />
                  <span>No conversations yet.</span>
                  <small>Your chat history will appear here.</small>
                </div>
              )}

            {conversations.map((conversation) => (
              <ConversationItem
                key={conversation.id}
                conversation={conversation}
                active={conversation.id === selectedConversationId}
                onClick={() =>
                  handleSelectConversation(conversation)
                }
              />
            ))}
          </div>

          <div className="assistant-history-footer">
            <CheckCircle2 size={15} />
            <span>Private repository context</span>
          </div>
        </aside>

        <main className="assistant-chat-panel">
          <header className="assistant-chat-header">
            <div className="assistant-chat-heading-icon">
              <Bot size={20} />
            </div>

            <div>
              <h2>RepoMind AI</h2>
              <p>
                {selectedRepository
                  ? selectedRepository.full_name
                  : "Select a repository to begin"}
              </p>
            </div>

            {canChat && (
              <div className="assistant-ready-indicator">
                <span />
                Indexed repository
              </div>
            )}
          </header>

          <div className="assistant-messages">
            {!effectiveRepositoryId && !repositoriesPending && (
              <div className="assistant-empty-state">
                <div className="assistant-empty-icon">
                  <Bot size={31} />
                </div>
                <h3>Connect a repository to get started</h3>
                <p>
                  Select a connected repository to ask questions
                  about its source code.
                </p>
              </div>
            )}

            {effectiveRepositoryId &&
              selectedRepository &&
              !selectedRepository.active_scan_id && (
                <div className="assistant-empty-state">
                  <div className="assistant-empty-icon">
                    <FileCode2 size={30} />
                  </div>
                  <h3>This repository has not been indexed</h3>
                  <p>
                    Complete repository indexing before asking
                    source-specific questions.
                  </p>
                </div>
              )}

            {effectiveRepositoryId &&
              canChat &&
              !selectedConversationId &&
              visibleMessages.length === 0 && (
                <div className="assistant-empty-state">
                  <div className="assistant-empty-icon">
                    <Sparkles size={30} />
                  </div>

                  <h3>Understand your codebase</h3>

                  <p>
                    Ask RepoMind to explain functions, trace workflows,
                    find implementations, and explore dependencies.
                  </p>

                  <div className="assistant-suggestions">
                    {suggestedQuestions.map((question) => (
                      <button
                        key={question}
                        type="button"
                        onClick={() => setDraft(question)}
                      >
                        <MessageSquare size={15} />
                        {question}
                      </button>
                    ))}
                  </div>
                </div>
              )}

            {selectedConversationId && messagesPending && (
              <div className="assistant-message-state">
                <LoaderCircle size={21} className="status-spinner" />
                Loading conversation...
              </div>
            )}

            {selectedConversationId && messagesError && (
              <div className="assistant-message-state assistant-history-error">
                <AlertCircle size={18} />
                <span>
                  {getApiError(messagesErrorObject)}
                </span>
                <button
                  type="button"
                  onClick={() => void refetchMessages()}
                >
                  Retry
                </button>
              </div>
            )}

            {!messagesPending &&
              !messagesError &&
              visibleMessages.map((message) => (
                <MessageBubble key={message.id} message={message} />
              ))}

            {sendMessage.isPending && (
              <div className="assistant-thinking">
                <div className="assistant-message-avatar">
                  <Bot size={18} />
                </div>
                <div>
                  <strong>RepoMind is thinking</strong>
                  <span>
                    <i />
                    <i />
                    <i />
                  </span>
                </div>
              </div>
            )}

            <div />
          </div>

          {submitError && (
            <div className="assistant-error-banner assistant-submit-error" role="alert">
              <AlertCircle size={16} />
              <span>{submitError}</span>
              <button
                type="button"
                onClick={() => setSubmitError(null)}
                aria-label="Dismiss error"
              >
                ×
              </button>
            </div>
          )}

          {canChat && (
            <form
              className="assistant-composer"
              onSubmit={handleSubmit}
            >
              <textarea
                value={draft}
                onChange={(event) => setDraft(event.target.value)}
                onKeyDown={handleComposerKeyDown}
                placeholder="Ask anything about this repository..."
                aria-label="Message RepoMind"
                maxLength={12000}
                rows={3}
                disabled={sendMessage.isPending}
              />

              <div className="assistant-composer-footer">
                <span>
                  <Clock3 size={13} />
                  Enter to send · Shift + Enter for a new line
                </span>

                <button
                  type="submit"
                  disabled={
                    !draft.trim() || sendMessage.isPending
                  }
                >
                  {sendMessage.isPending ? (
                    <LoaderCircle
                      size={16}
                      className="status-spinner"
                    />
                  ) : (
                    <Send size={16} />
                  )}
                  Send
                </button>
              </div>
            </form>
          )}

          {!canChat && effectiveRepositoryId && (
            <div className="assistant-composer-disabled">
              Index this repository to enable AI chat.
            </div>
          )}
        </main>
      </section>
    </div>
  );
}
