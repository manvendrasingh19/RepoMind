import { api } from "../lib/api";

import type {
  AssistantChatRequest,
  AssistantChatResponse,
  AssistantConversation,
  AssistantMessage,
} from "../types/assistant";

export async function fetchAssistantConversations(
  repositoryId: string,
): Promise<AssistantConversation[]> {
  const response = await api.get<AssistantConversation[]>(
    `/repositories/${repositoryId}/assistant/conversations`,
    {
      params: {
        skip: 0,
        limit: 100,
      },
    },
  );

  return response.data;
}

export async function fetchAssistantMessages(
  repositoryId: string,
  conversationId: string,
): Promise<AssistantMessage[]> {
  const response = await api.get<AssistantMessage[]>(
    `/repositories/${repositoryId}/assistant/conversations/${conversationId}/messages`,
    {
      params: {
        skip: 0,
        limit: 100,
      },
    },
  );

  return response.data;
}

export async function sendAssistantMessage(
  repositoryId: string,
  payload: AssistantChatRequest,
): Promise<AssistantChatResponse> {
  const response = await api.post<AssistantChatResponse>(
    `/repositories/${repositoryId}/assistant/chat`,
    payload,
  );

  return response.data;
}
