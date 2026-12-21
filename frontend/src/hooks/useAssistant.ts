import {
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";

import {
  fetchAssistantConversations,
  fetchAssistantMessages,
  sendAssistantMessage,
} from "../api/assistant";

import type {
  AssistantChatRequest,
  AssistantChatResponse,
} from "../types/assistant";

export const assistantConversationsQueryKey = (
  repositoryId: string,
) => ["assistant-conversations", repositoryId] as const;

export const assistantMessagesQueryKey = (
  repositoryId: string,
  conversationId: string,
) => ["assistant-messages", repositoryId, conversationId] as const;

export function useAssistantConversations(repositoryId: string) {
  return useQuery({
    queryKey: assistantConversationsQueryKey(repositoryId),
    queryFn: () => fetchAssistantConversations(repositoryId),
    enabled: Boolean(repositoryId),
    staleTime: 10_000,
  });
}

export function useAssistantMessages(
  repositoryId: string,
  conversationId: string | null,
) {
  return useQuery({
    queryKey: assistantMessagesQueryKey(
      repositoryId,
      conversationId ?? "",
    ),
    queryFn: () =>
      fetchAssistantMessages(repositoryId, conversationId!),
    enabled: Boolean(repositoryId && conversationId),
    staleTime: 0,
  });
}

export interface SendAssistantMessageVariables {
  repositoryId: string;
  message: string;
  conversationId?: string;
}

export function useSendAssistantMessage() {
  const queryClient = useQueryClient();

  return useMutation<
    AssistantChatResponse,
    Error,
    SendAssistantMessageVariables
  >({
    mutationFn: ({
      repositoryId,
      message,
      conversationId,
    }) => {
      const payload: AssistantChatRequest = {
        message,
        ...(conversationId
          ? { conversation_id: conversationId }
          : {}),
      };

      return sendAssistantMessage(repositoryId, payload);
    },

    onSuccess: async (response, variables) => {
      await Promise.all([
        queryClient.invalidateQueries({
          queryKey: assistantConversationsQueryKey(
            variables.repositoryId,
          ),
        }),

        queryClient.invalidateQueries({
          queryKey: assistantMessagesQueryKey(
            variables.repositoryId,
            response.conversation_id,
          ),
        }),
      ]);
    },
  });
}
