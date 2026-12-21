export type AssistantMessageRole = "user" | "assistant" | "system";

export interface AssistantCitation {
  file_id: string;
  file_path: string;
  start_line: number;
  end_line: number;
  symbol_id: string | null;
  qualified_name: string | null;
  relevance_score: number | null;
}

export interface AssistantConversation {
  id: string;
  repository_id: string;
  title: string;
  created_at: string;
  updated_at: string;
}

export interface AssistantMessage {
  id: string;
  conversation_id: string;
  role: AssistantMessageRole;
  content: string;
  citations: AssistantCitation[];
  created_at: string;
}

export interface AssistantChatRequest {
  message: string;
  conversation_id?: string;
}

export interface AssistantChatResponse {
  conversation_id: string;
  user_message_id: string;
  assistant_message_id: string;
  answer: string;
  citations: AssistantCitation[];
  model: string;
  retrieved_chunks: number;
}
