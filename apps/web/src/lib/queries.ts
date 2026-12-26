"use client";

import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  api,
  apiFetch,
  problemMessage,
  unwrap,
  type ApiKeyIn,
  type ChannelIn,
  type ChannelUpdate,
  type ConnectedDatasetIn,
  type ConnectionIn,
  type ConnectionUpdate,
  type DatasetDetail,
  type SemanticModel,
  type Schemas,
} from "./api/client";

const ws = (workspaceId: string) => ({ path: { workspace_id: workspaceId } });

export const keys = {
  me: ["me"] as const,
  workspaces: ["workspaces"] as const,
  datasets: (w: string) => ["datasets", w] as const,
  dataset: (w: string, d: string) => ["dataset", w, d] as const,
  preview: (w: string, d: string, v: string | undefined) => ["preview", w, d, v] as const,
  runs: (w: string, d?: string) => ["runs", w, d ?? "all"] as const,
  run: (w: string, r: string) => ["run", w, r] as const,
  conversations: (w: string) => ["conversations", w] as const,
  conversation: (w: string, c: string) => ["conversation", w, c] as const,
  usage: (w: string, days: number) => ["usage", w, days] as const,
  dashboards: (w: string) => ["dashboards", w] as const,
  dashboard: (w: string, d: string) => ["dashboard", w, d] as const,
  alerts: (w: string, unread: boolean) => ["alerts", w, unread] as const,
  unread: (w: string) => ["alerts-unread", w] as const,
  schedule: (w: string, d: string) => ["schedule", w, d] as const,
  channels: (w: string) => ["channels", w] as const,
  connections: (w: string) => ["connections", w] as const,
  sourceList: (w: string, c: string) => ["source-list", w, c] as const,
  members: (w: string) => ["members", w] as const,
  apiKeys: (w: string) => ["api-keys", w] as const,
  audit: (w: string, action: string) => ["audit", w, action] as const,
  invitations: (w: string) => ["invitations", w] as const,
  invitation: (token: string) => ["invitation", token] as const,
};

/** Sign-in methods besides email and password (public, for the sign-in page). */
export function useAuthProviders() {
  return useQuery({
    queryKey: ["auth-providers"],
    queryFn: async () => unwrap(await api.GET("/api/v1/auth/providers")),
    staleTime: 5 * 60_000,
  });
}

export function useMe() {
  return useQuery({ queryKey: keys.me, queryFn: async () => unwrap(await api.GET("/api/v1/auth/me")) });
}

export function useWorkspaces() {
  return useQuery({
    queryKey: keys.workspaces,
    queryFn: async () => unwrap(await api.GET("/api/v1/workspaces")),
  });
}

export function useWorkspace(workspaceId: string) {
  const { data, ...rest } = useWorkspaces();
  return { data: data?.find((w) => w.id === workspaceId), ...rest };
}

export function useDatasets(workspaceId: string) {
  return useQuery({
    queryKey: keys.datasets(workspaceId),
    queryFn: async () =>
      unwrap(await api.GET("/api/v1/workspaces/{workspace_id}/datasets", { params: ws(workspaceId) })),
    // Keep polling while any upload or refresh is still being processed.
    refetchInterval: (query) =>
      query.state.data?.some((d) => busy(d.latest_version?.status) || busy(d.newer_version?.status)) ? 2000 : false,
  });
}

const busy = (status: string | undefined) => status === "pending" || status === "ingesting";

const settled = (d: DatasetDetail | undefined) =>
  (d?.latest_version?.status === "ready" || d?.latest_version?.status === "failed") && !busy(d.newer_version?.status);

export function useDataset(workspaceId: string, datasetId: string) {
  return useQuery({
    queryKey: keys.dataset(workspaceId, datasetId),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/workspaces/{workspace_id}/datasets/{dataset_id}", {
          params: { path: { workspace_id: workspaceId, dataset_id: datasetId } },
        }),
      ),
    refetchInterval: (query) => (settled(query.state.data) ? false : 2000),
  });
}

export function usePreview(workspaceId: string, datasetId: string, versionId: string | undefined) {
  return useQuery({
    queryKey: keys.preview(workspaceId, datasetId, versionId),
    enabled: Boolean(versionId),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/workspaces/{workspace_id}/datasets/{dataset_id}/preview", {
          params: { path: { workspace_id: workspaceId, dataset_id: datasetId } },
        }),
      ),
  });
}

export function useRuns(workspaceId: string, datasetId?: string) {
  return useQuery({
    queryKey: keys.runs(workspaceId, datasetId),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/workspaces/{workspace_id}/runs", {
          params: { path: { workspace_id: workspaceId }, query: datasetId ? { dataset_id: datasetId } : {} },
        }),
      ),
  });
}

export function useRun(workspaceId: string, runId: string) {
  return useQuery({
    queryKey: keys.run(workspaceId, runId),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/workspaces/{workspace_id}/runs/{run_id}", {
          params: { path: { workspace_id: workspaceId, run_id: runId } },
        }),
      ),
  });
}

export function useConversations(workspaceId: string) {
  return useQuery({
    queryKey: keys.conversations(workspaceId),
    queryFn: async () =>
      unwrap(await api.GET("/api/v1/workspaces/{workspace_id}/conversations", { params: ws(workspaceId) })),
  });
}

export function useConversation(workspaceId: string, conversationId: string) {
  return useQuery({
    queryKey: keys.conversation(workspaceId, conversationId),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/workspaces/{workspace_id}/conversations/{conversation_id}", {
          params: { path: { workspace_id: workspaceId, conversation_id: conversationId } },
        }),
      ),
  });
}

export function useUploadDataset(workspaceId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async ({ file, name }: { file: File; name?: string }) => {
      const form = new FormData();
      form.set("file", file);
      if (name) form.set("name", name);
      const response = await apiFetch(`/api/v1/workspaces/${workspaceId}/datasets`, { method: "POST", body: form });
      const body: unknown = await response.json().catch(() => null);
      if (!response.ok) throw new Error(problemMessage(body, "The upload failed. Try again."));
      return body as DatasetDetail;
    },
    onSuccess: () => client.invalidateQueries({ queryKey: keys.datasets(workspaceId) }),
  });
}

export function useStartRun(workspaceId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (datasetId: string) =>
      unwrap(
        await api.POST("/api/v1/workspaces/{workspace_id}/runs", {
          params: ws(workspaceId),
          body: { dataset_id: datasetId, sensitivity: "medium" },
        }),
      ),
    onSuccess: (run) => client.invalidateQueries({ queryKey: keys.runs(workspaceId, run.dataset_id) }),
  });
}

export function useReview(workspaceId: string, runId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (body: { decision: "approve" | "request_changes"; feedback?: string }) =>
      unwrap(
        await api.POST("/api/v1/workspaces/{workspace_id}/runs/{run_id}/review", {
          params: { path: { workspace_id: workspaceId, run_id: runId } },
          body,
        }),
      ),
    onSuccess: (run) => client.setQueryData(keys.run(workspaceId, runId), run),
  });
}

export function useStartConversation(workspaceId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (datasetId: string) =>
      unwrap(
        await api.POST("/api/v1/workspaces/{workspace_id}/conversations", {
          params: ws(workspaceId),
          body: { dataset_id: datasetId },
        }),
      ),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.conversations(workspaceId) }),
  });
}

export function useAiUsage(workspaceId: string, days: number) {
  return useQuery({
    queryKey: keys.usage(workspaceId, days),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/workspaces/{workspace_id}/ai/usage", {
          params: { path: { workspace_id: workspaceId }, query: { days } },
        }),
      ),
  });
}

export function useUpdateWorkspace(workspaceId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (body: Schemas["WorkspaceUpdate"]) =>
      unwrap(await api.PATCH("/api/v1/workspaces/{workspace_id}", { params: ws(workspaceId), body })),
    onSuccess: () => {
      client.invalidateQueries({ queryKey: keys.workspaces });
      client.invalidateQueries({ queryKey: ["usage", workspaceId] });
    },
  });
}

// ----------------------------------------------------------------------------- dashboards

const dash = (workspaceId: string, dashboardId: string) => ({
  path: { workspace_id: workspaceId, dashboard_id: dashboardId },
});

export function useDashboards(workspaceId: string) {
  return useQuery({
    queryKey: keys.dashboards(workspaceId),
    queryFn: async () =>
      unwrap(await api.GET("/api/v1/workspaces/{workspace_id}/dashboards", { params: ws(workspaceId) })),
  });
}

export function useDashboard(workspaceId: string, dashboardId: string) {
  return useQuery({
    queryKey: keys.dashboard(workspaceId, dashboardId),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/workspaces/{workspace_id}/dashboards/{dashboard_id}", {
          params: dash(workspaceId, dashboardId),
        }),
      ),
  });
}

/** Every dashboard mutation refreshes the list and the dashboard it touched. */
function useDashboardMutation<TArgs, TResult>(
  workspaceId: string,
  fn: (args: TArgs) => Promise<TResult>,
  dashboardOf: (args: TArgs, result: TResult) => string | undefined,
) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: (result, args) => {
      client.invalidateQueries({ queryKey: keys.dashboards(workspaceId) });
      const id = dashboardOf(args, result);
      if (id) client.invalidateQueries({ queryKey: keys.dashboard(workspaceId, id) });
    },
  });
}

export function useCreateDashboard(workspaceId: string) {
  return useDashboardMutation(
    workspaceId,
    async (body: Schemas["DashboardIn"]) =>
      unwrap(await api.POST("/api/v1/workspaces/{workspace_id}/dashboards", { params: ws(workspaceId), body })),
    (_, result) => result.id,
  );
}

export function useUpdateDashboard(workspaceId: string, dashboardId: string) {
  return useDashboardMutation(
    workspaceId,
    async (body: Schemas["DashboardUpdate"]) =>
      unwrap(
        await api.PATCH("/api/v1/workspaces/{workspace_id}/dashboards/{dashboard_id}", {
          params: dash(workspaceId, dashboardId),
          body,
        }),
      ),
    () => dashboardId,
  );
}

export function useDeleteDashboard(workspaceId: string) {
  return useDashboardMutation(
    workspaceId,
    async (dashboardId: string) => {
      const { error } = await api.DELETE("/api/v1/workspaces/{workspace_id}/dashboards/{dashboard_id}", {
        params: dash(workspaceId, dashboardId),
      });
      if (error) throw new Error(problemMessage(error));
    },
    () => undefined,
  );
}

export function useAddWidget(workspaceId: string) {
  return useDashboardMutation(
    workspaceId,
    async ({ dashboardId, body }: { dashboardId: string; body: Schemas["WidgetIn"] }) =>
      unwrap(
        await api.POST("/api/v1/workspaces/{workspace_id}/dashboards/{dashboard_id}/widgets", {
          params: dash(workspaceId, dashboardId),
          body,
        }),
      ),
    (args) => args.dashboardId,
  );
}

export function useUpdateWidget(workspaceId: string, dashboardId: string) {
  return useDashboardMutation(
    workspaceId,
    async ({ widgetId, body }: { widgetId: string; body: Schemas["WidgetUpdate"] }) =>
      unwrap(
        await api.PATCH("/api/v1/workspaces/{workspace_id}/dashboards/{dashboard_id}/widgets/{widget_id}", {
          params: { path: { workspace_id: workspaceId, dashboard_id: dashboardId, widget_id: widgetId } },
          body,
        }),
      ),
    () => dashboardId,
  );
}

export function useDeleteWidget(workspaceId: string, dashboardId: string) {
  return useDashboardMutation(
    workspaceId,
    async (widgetId: string) => {
      const { error } = await api.DELETE(
        "/api/v1/workspaces/{workspace_id}/dashboards/{dashboard_id}/widgets/{widget_id}",
        { params: { path: { workspace_id: workspaceId, dashboard_id: dashboardId, widget_id: widgetId } } },
      );
      if (error) throw new Error(problemMessage(error));
    },
    () => dashboardId,
  );
}

export function useSetLayout(workspaceId: string, dashboardId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (widgetIds: string[]) =>
      unwrap(
        await api.PUT("/api/v1/workspaces/{workspace_id}/dashboards/{dashboard_id}/layout", {
          params: dash(workspaceId, dashboardId),
          body: { widget_ids: widgetIds },
        }),
      ),
    onSuccess: (detail) => client.setQueryData(keys.dashboard(workspaceId, dashboardId), detail),
  });
}

export function useRefreshDashboard(workspaceId: string, dashboardId: string) {
  return useDashboardMutation(
    workspaceId,
    async () =>
      unwrap(
        await api.POST("/api/v1/workspaces/{workspace_id}/dashboards/{dashboard_id}/refresh", {
          params: dash(workspaceId, dashboardId),
        }),
      ),
    () => dashboardId,
  );
}

export function useShareDashboard(workspaceId: string, dashboardId: string) {
  return useDashboardMutation(
    workspaceId,
    async () =>
      unwrap(
        await api.POST("/api/v1/workspaces/{workspace_id}/dashboards/{dashboard_id}/share", {
          params: dash(workspaceId, dashboardId),
        }),
      ),
    () => dashboardId,
  );
}

export function useUnshareDashboard(workspaceId: string, dashboardId: string) {
  return useDashboardMutation(
    workspaceId,
    async () => {
      const { error } = await api.DELETE("/api/v1/workspaces/{workspace_id}/dashboards/{dashboard_id}/share", {
        params: dash(workspaceId, dashboardId),
      });
      if (error) throw new Error(problemMessage(error));
    },
    () => dashboardId,
  );
}

export function useSharedDashboard(token: string) {
  return useQuery({
    queryKey: ["shared", token],
    retry: false,
    queryFn: async () => unwrap(await api.GET("/api/v1/shared/{token}", { params: { path: { token } } })),
  });
}

// ---------------------------------------------------------------- alerts

const UNREAD_POLL_MS = 60_000;

export function useAlerts(workspaceId: string, unread: boolean) {
  return useQuery({
    queryKey: keys.alerts(workspaceId, unread),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/workspaces/{workspace_id}/alerts", {
          params: { path: { workspace_id: workspaceId }, query: { unread } },
        }),
      ),
  });
}

/** Drives the sidebar badge: polled, and refreshed whenever an alert is read. */
export function useUnreadAlerts(workspaceId: string) {
  return useQuery({
    queryKey: keys.unread(workspaceId),
    queryFn: async () =>
      unwrap(await api.GET("/api/v1/workspaces/{workspace_id}/alerts/unread", { params: ws(workspaceId) })),
    refetchInterval: UNREAD_POLL_MS,
    refetchIntervalInBackground: false,
  });
}

function useAlertMutation<T>(workspaceId: string, fn: (arg: T) => Promise<unknown>) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSettled: () => {
      void client.invalidateQueries({ queryKey: ["alerts", workspaceId] });
      void client.invalidateQueries({ queryKey: keys.unread(workspaceId) });
    },
  });
}

export function useMarkAlertRead(workspaceId: string) {
  return useAlertMutation(workspaceId, async (alertId: string) =>
    unwrap(
      await api.POST("/api/v1/workspaces/{workspace_id}/alerts/{alert_id}/read", {
        params: { path: { workspace_id: workspaceId, alert_id: alertId } },
      }),
    ),
  );
}

export function useMarkAllAlertsRead(workspaceId: string) {
  return useAlertMutation(workspaceId, async () =>
    unwrap(await api.POST("/api/v1/workspaces/{workspace_id}/alerts/read-all", { params: ws(workspaceId) })),
  );
}

export function useSchedule(workspaceId: string, datasetId: string) {
  return useQuery({
    queryKey: keys.schedule(workspaceId, datasetId),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/workspaces/{workspace_id}/datasets/{dataset_id}/schedule", {
          params: { path: { workspace_id: workspaceId, dataset_id: datasetId } },
        }),
      ),
  });
}

export type Frequency = "off" | "daily" | "weekly";

/** Change how often the dataset is re-analysed, and (optionally) who gets each report by email. */
export function useSetSchedule(workspaceId: string, datasetId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async ({ frequency, reportRecipients }: { frequency: Frequency; reportRecipients?: string[] }) =>
      unwrap(
        await api.PUT("/api/v1/workspaces/{workspace_id}/datasets/{dataset_id}/schedule", {
          params: { path: { workspace_id: workspaceId, dataset_id: datasetId } },
          body: { frequency, report_recipients: reportRecipients },
        }),
      ),
    onSuccess: (data) => client.setQueryData(keys.schedule(workspaceId, datasetId), data),
  });
}

// ---------------------------------------------------------------- reports

export type ReportFormat = "pdf" | "html" | "md";

/** Fetch a run's report and save it with the server's file name. */
export function useDownloadReport(workspaceId: string, runId: string) {
  return useMutation({
    mutationFn: async (format: ReportFormat) => {
      const response = await apiFetch(
        `/api/v1/workspaces/${encodeURIComponent(workspaceId)}/runs/${encodeURIComponent(runId)}/report?format=${format}`,
      );
      if (!response.ok) {
        throw new Error(problemMessage(await response.json().catch(() => null), "The report couldn't be made. Try again."));
      }
      const name =
        /filename="([^"]+)"/.exec(response.headers.get("content-disposition") ?? "")?.[1] ?? `report.${format}`;
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = url;
      link.download = name;
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 10_000);
      return name;
    },
  });
}

export function useEmailReport(workspaceId: string, runId: string) {
  return useMutation({
    mutationFn: async (recipients: string[]) =>
      unwrap(
        await api.POST("/api/v1/workspaces/{workspace_id}/runs/{run_id}/report/email", {
          params: { path: { workspace_id: workspaceId, run_id: runId } },
          body: { recipients },
        }),
      ),
  });
}

// ---------------------------------------------------------------- column roles

/** Ask the AI what each column means. A proposal only: nothing is saved. */
export function useSuggestColumnRoles(workspaceId: string, datasetId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async () =>
      unwrap(
        await api.POST("/api/v1/workspaces/{workspace_id}/datasets/{dataset_id}/semantic-model/suggest", {
          params: { path: { workspace_id: workspaceId, dataset_id: datasetId } },
        }),
      ),
    onSuccess: () => client.invalidateQueries({ queryKey: ["usage", workspaceId] }),
  });
}

export function useSaveColumnRoles(workspaceId: string, datasetId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (model: SemanticModel) =>
      unwrap(
        await api.PUT("/api/v1/workspaces/{workspace_id}/datasets/{dataset_id}/semantic-model", {
          params: { path: { workspace_id: workspaceId, dataset_id: datasetId } },
          body: model,
        }),
      ),
    onSuccess: (version) => {
      // Show the saved roles at once; the refetch then confirms them.
      client.setQueryData<DatasetDetail>(keys.dataset(workspaceId, datasetId), (old) =>
        old ? { ...old, latest_version: version } : old,
      );
      return client.invalidateQueries({ queryKey: keys.dataset(workspaceId, datasetId) });
    },
  });
}

// ---------------------------------------------------------------- notifications

export function useChannels(workspaceId: string) {
  return useQuery({
    queryKey: keys.channels(workspaceId),
    queryFn: async () =>
      unwrap(await api.GET("/api/v1/workspaces/{workspace_id}/notifications", { params: ws(workspaceId) })),
  });
}

function useChannelMutation<T, R>(workspaceId: string, fn: (arg: T) => Promise<R>) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSettled: () => client.invalidateQueries({ queryKey: keys.channels(workspaceId) }),
  });
}

export function useCreateChannel(workspaceId: string) {
  return useChannelMutation(workspaceId, async (body: ChannelIn) =>
    unwrap(await api.POST("/api/v1/workspaces/{workspace_id}/notifications", { params: ws(workspaceId), body })),
  );
}

export function useUpdateChannel(workspaceId: string) {
  return useChannelMutation(workspaceId, async ({ id, ...body }: ChannelUpdate & { id: string }) =>
    unwrap(
      await api.PATCH("/api/v1/workspaces/{workspace_id}/notifications/{channel_id}", {
        params: { path: { workspace_id: workspaceId, channel_id: id } },
        body,
      }),
    ),
  );
}

export function useDeleteChannel(workspaceId: string) {
  return useChannelMutation(workspaceId, async (id: string) => {
    const { error, response } = await api.DELETE("/api/v1/workspaces/{workspace_id}/notifications/{channel_id}", {
      params: { path: { workspace_id: workspaceId, channel_id: id } },
    });
    if (error || !response.ok) throw new Error(problemMessage(error, "Couldn't remove this channel."));
  });
}

export function useTestChannel(workspaceId: string) {
  return useChannelMutation(workspaceId, async (id: string) =>
    unwrap(
      await api.POST("/api/v1/workspaces/{workspace_id}/notifications/{channel_id}/test", {
        params: { path: { workspace_id: workspaceId, channel_id: id } },
      }),
    ),
  );
}

export function useRotateSigningSecret(workspaceId: string) {
  return useChannelMutation(workspaceId, async (id: string) =>
    unwrap(
      await api.POST("/api/v1/workspaces/{workspace_id}/notifications/{channel_id}/rotate-secret", {
        params: { path: { workspace_id: workspaceId, channel_id: id } },
      }),
    ),
  );
}

export function useChannelOptions(workspaceId: string) {
  return useQuery({
    queryKey: [...keys.channels(workspaceId), "options"],
    queryFn: async () =>
      unwrap(await api.GET("/api/v1/workspaces/{workspace_id}/notifications/options", { params: ws(workspaceId) })),
  });
}

// ---------------------------------------------------------------- data sources

export function useConnections(workspaceId: string, enabled = true) {
  return useQuery({
    queryKey: keys.connections(workspaceId),
    queryFn: async () =>
      unwrap(await api.GET("/api/v1/workspaces/{workspace_id}/connections", { params: ws(workspaceId) })),
    enabled,
  });
}

function useConnectionMutation<T, R>(workspaceId: string, fn: (arg: T) => Promise<R>) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSettled: () => client.invalidateQueries({ queryKey: keys.connections(workspaceId) }),
  });
}

const connection = (workspaceId: string, id: string) => ({
  params: { path: { workspace_id: workspaceId, connection_id: id } },
});

export function useCreateConnection(workspaceId: string) {
  return useConnectionMutation(workspaceId, async (body: ConnectionIn) =>
    unwrap(await api.POST("/api/v1/workspaces/{workspace_id}/connections", { params: ws(workspaceId), body })),
  );
}

export function useUpdateConnection(workspaceId: string) {
  return useConnectionMutation(workspaceId, async ({ id, ...body }: ConnectionUpdate & { id: string }) =>
    unwrap(await api.PATCH("/api/v1/workspaces/{workspace_id}/connections/{connection_id}", { ...connection(workspaceId, id), body })),
  );
}

export function useDeleteConnection(workspaceId: string) {
  const client = useQueryClient();
  return useConnectionMutation(workspaceId, async (id: string) => {
    const { error, response } = await api.DELETE(
      "/api/v1/workspaces/{workspace_id}/connections/{connection_id}",
      connection(workspaceId, id),
    );
    if (error || !response.ok) throw new Error(problemMessage(error, "Couldn't remove this data source."));
    await client.invalidateQueries({ queryKey: keys.datasets(workspaceId) });
  });
}

/** Try settings before saving them (an answer, not an error, when they don't work). */
export function useCheckSettings(workspaceId: string) {
  return useMutation({
    mutationFn: async (body: Schemas["ConnectionCheckIn"]) =>
      unwrap(await api.POST("/api/v1/workspaces/{workspace_id}/connections/check", { params: ws(workspaceId), body })),
  });
}

export function useCheckConnection(workspaceId: string) {
  return useConnectionMutation(workspaceId, async (id: string) =>
    unwrap(await api.POST("/api/v1/workspaces/{workspace_id}/connections/{connection_id}/check", connection(workspaceId, id))),
  );
}

/** Tables or collections to import from. Connects live, so it is fetched once per visit. */
export function useSourceList(workspaceId: string, connectionId: string, enabled: boolean) {
  return useQuery({
    queryKey: keys.sourceList(workspaceId, connectionId),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/workspaces/{workspace_id}/connections/{connection_id}/sources", connection(workspaceId, connectionId)),
      ).items,
    enabled,
    staleTime: 5 * 60_000,
    retry: false,
  });
}

export function usePreviewSource(workspaceId: string, connectionId: string) {
  return useMutation({
    mutationFn: async (query: Schemas["SourcePreviewIn"]["query"]) =>
      unwrap(
        await api.POST("/api/v1/workspaces/{workspace_id}/connections/{connection_id}/preview", {
          ...connection(workspaceId, connectionId),
          body: { query },
        }),
      ),
  });
}

export function useImportDataset(workspaceId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (body: ConnectedDatasetIn) =>
      unwrap(await api.POST("/api/v1/workspaces/{workspace_id}/datasets/connected", { params: ws(workspaceId), body })),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: keys.datasets(workspaceId) });
      void client.invalidateQueries({ queryKey: keys.connections(workspaceId) });
    },
  });
}

export function useRefreshDataset(workspaceId: string, datasetId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async () =>
      unwrap(
        await api.POST("/api/v1/workspaces/{workspace_id}/datasets/{dataset_id}/refresh", {
          params: { path: { workspace_id: workspaceId, dataset_id: datasetId } },
        }),
      ),
    onSettled: () => {
      void client.invalidateQueries({ queryKey: keys.dataset(workspaceId, datasetId) });
      void client.invalidateQueries({ queryKey: keys.datasets(workspaceId) });
    },
  });
}

// ----------------------------------------------------------------------------- team

type Role = Schemas["MemberOut"]["role"];

export function useMembers(workspaceId: string) {
  return useQuery({
    queryKey: keys.members(workspaceId),
    queryFn: async () => unwrap(await api.GET("/api/v1/workspaces/{workspace_id}/members", { params: ws(workspaceId) })),
  });
}

function useTeamMutation<T, R>(workspaceId: string, fn: (arg: T) => Promise<R>) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSettled: async () => {
      await client.invalidateQueries({ queryKey: keys.members(workspaceId) });
      await client.invalidateQueries({ queryKey: keys.invitations(workspaceId) });
    },
  });
}

export function useChangeRole(workspaceId: string) {
  return useTeamMutation(workspaceId, async ({ userId, role }: { userId: string; role: Role }) =>
    unwrap(
      await api.PATCH("/api/v1/workspaces/{workspace_id}/members/{user_id}", {
        params: { path: { workspace_id: workspaceId, user_id: userId } },
        body: { role },
      }),
    ),
  );
}

export function useRemoveMember(workspaceId: string) {
  return useTeamMutation(workspaceId, async (userId: string) => {
    const result = await api.DELETE("/api/v1/workspaces/{workspace_id}/members/{user_id}", {
      params: { path: { workspace_id: workspaceId, user_id: userId } },
    });
    if (result.error !== undefined) throw new Error(problemMessage(result.error));
  });
}

export function useInvitations(workspaceId: string, enabled = true) {
  return useQuery({
    queryKey: keys.invitations(workspaceId),
    queryFn: async () =>
      unwrap(await api.GET("/api/v1/workspaces/{workspace_id}/invitations", { params: ws(workspaceId) })),
    enabled,
  });
}

export function useInvite(workspaceId: string) {
  return useTeamMutation(workspaceId, async (body: { email: string; role: Role }) =>
    unwrap(await api.POST("/api/v1/workspaces/{workspace_id}/invitations", { params: ws(workspaceId), body })),
  );
}

export function useResendInvitation(workspaceId: string) {
  return useTeamMutation(workspaceId, async (id: string) =>
    unwrap(
      await api.POST("/api/v1/workspaces/{workspace_id}/invitations/{invitation_id}/resend", {
        params: { path: { workspace_id: workspaceId, invitation_id: id } },
      }),
    ),
  );
}

export function useWithdrawInvitation(workspaceId: string) {
  return useTeamMutation(workspaceId, async (id: string) => {
    const result = await api.DELETE("/api/v1/workspaces/{workspace_id}/invitations/{invitation_id}", {
      params: { path: { workspace_id: workspaceId, invitation_id: id } },
    });
    if (result.error !== undefined) throw new Error(problemMessage(result.error));
  });
}

export function useInvitationPreview(token: string) {
  return useQuery({
    queryKey: keys.invitation(token),
    queryFn: async () => unwrap(await api.GET("/api/v1/invitations/{token}", { params: { path: { token } } })),
    retry: false,
  });
}

export function useAcceptInvitation(token: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async () =>
      unwrap(await api.POST("/api/v1/invitations/{token}/accept", { params: { path: { token } } })),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.workspaces }),
  });
}

// ---------------------------------------------------------------- API keys

export function useApiKeys(workspaceId: string, enabled = true) {
  return useQuery({
    queryKey: keys.apiKeys(workspaceId),
    enabled,
    queryFn: async () => unwrap(await api.GET("/api/v1/workspaces/{workspace_id}/api-keys", { params: ws(workspaceId) })),
  });
}

export function useCreateApiKey(workspaceId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (body: ApiKeyIn) =>
      unwrap(await api.POST("/api/v1/workspaces/{workspace_id}/api-keys", { params: ws(workspaceId), body })),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.apiKeys(workspaceId) }),
  });
}

export function useRevokeApiKey(workspaceId: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (keyId: string) => {
      const result = await api.DELETE("/api/v1/workspaces/{workspace_id}/api-keys/{key_id}", {
        params: { path: { workspace_id: workspaceId, key_id: keyId } },
      });
      if (result.error !== undefined) throw new Error(problemMessage(result.error));
    },
    onSuccess: () => client.invalidateQueries({ queryKey: keys.apiKeys(workspaceId) }),
  });
}

// ---------------------------------------------------------------- audit log

export const AUDIT_PAGE = 50;

/** Newest first, a page at a time. `action` is "" (everything), an exact action, or a group like "dataset.". */
export function useAuditLog(workspaceId: string, action: string, enabled = true) {
  return useInfiniteQuery({
    queryKey: keys.audit(workspaceId, action),
    enabled,
    initialPageParam: undefined as number | undefined,
    queryFn: async ({ pageParam }) =>
      unwrap(
        await api.GET("/api/v1/workspaces/{workspace_id}/audit", {
          params: {
            ...ws(workspaceId),
            query: { limit: AUDIT_PAGE, before: pageParam, action: action || undefined },
          },
        }),
      ),
    getNextPageParam: (last) => (last.length < AUDIT_PAGE ? undefined : last[last.length - 1]?.id),
  });
}
