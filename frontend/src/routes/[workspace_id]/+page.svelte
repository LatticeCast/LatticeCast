<!-- routes/[workspace_id]/+page.svelte — workspace home -->

<script lang="ts">
	import { onMount, onDestroy } from 'svelte';
	import { goto } from '$app/navigation';
	import { page } from '$app/stores';
	import {
		createTable,
		updateTable,
		deleteTable,
		createFromTemplate,
		createPmTemplate
	} from '$lib/backend/tables';
	import { updateWorkspace, deleteWorkspace } from '$lib/backend/workspaces';
	import {
		currentTableId,
		workspaces as workspacesStore,
		tables as tablesStore,
		initWorkspacesTables
	} from '$lib/stores/table_schemas.store';
	import type { Table, Workspace } from '$lib/types/table';
	import { T } from '$lib/UI/theme.svelte';
	import CreateWorkspaceModal from '$lib/components/sidebar/CreateWorkspaceModal.svelte';
	import { findWorkspace, workspacePath } from '$lib/utils/slugs';
	import { navigate, navigateToTable } from '$lib/utils/url';
	let loading = $state(true);
	let error = $state('');
	let showCreateWorkspace = $state(false);

	// Derive active workspace from URL params + store
	const activeWorkspace = $derived.by<Workspace | null>(() => {
		if (!$workspacesStore.length) return null;
		const wsParam = $page.params.workspace_id;
		if (!wsParam) return null;
		return findWorkspace(wsParam, $workspacesStore);
	});

	const activeTables = $derived(
		activeWorkspace
			? $tablesStore.filter((t) => t.workspace_id === activeWorkspace.workspace_id)
			: []
	);

	const activeWorkspaceLevel = $derived(activeWorkspace?.level ?? 'read');
	const canWriteWorkspace = $derived(
		activeWorkspaceLevel === 'write' || activeWorkspaceLevel === 'owner'
	);
	const canOwnWorkspace = $derived(activeWorkspaceLevel === 'owner');

	// Per-workspace create state
	let newTableNames = $state<Record<string, string>>({});
	let creating = $state<Record<string, boolean>>({});

	// Template modal
	let showTemplateModal = $state(false);
	let templateName = $state('');
	let workflowName = $state('');
	let crmName = $state('');
	let templateWorkspaceId = $state('');
	let creatingTemplate = $state(false);

	// Workspace settings dialog
	let wsSettingsTarget = $state<Workspace | null>(null);
	let wsRenameValue = $state('');
	let wsSaving = $state(false);
	let wsSettingsError = $state('');

	// Table settings dialog
	let tableSettingsTarget = $state<Table | null>(null);
	let tableRenameValue = $state('');
	let tableSaving = $state(false);
	let tableSettingsError = $state('');

	onMount(async () => {
		currentTableId.set(null);
		await loadData();
	});

	onDestroy(() => {});

	async function loadData() {
		loading = true;
		error = '';
		try {
			await initWorkspacesTables();
			rememberActiveWorkspace();
		} catch (e) {
			error = e instanceof Error ? e.message : 'Failed to load data';
		} finally {
			loading = false;
		}
	}

	function rememberActiveWorkspace() {
		if (!activeWorkspace || typeof localStorage === 'undefined') return;
		localStorage.setItem('lastWorkspace', activeWorkspace.workspace_id);
	}

	function openWsSettings(ws: Workspace, e: MouseEvent) {
		e.stopPropagation();
		wsSettingsTarget = ws;
		wsRenameValue = ws.workspace_name;
		wsSettingsError = '';
	}

	function closeWsSettings() {
		wsSettingsTarget = null;
		wsRenameValue = '';
		wsSettingsError = '';
	}

	async function handleWsRename() {
		if (!wsSettingsTarget) return;
		const name = wsRenameValue.trim();
		if (!name || name === wsSettingsTarget.workspace_name) {
			closeWsSettings();
			return;
		}
		const isActive = wsSettingsTarget.workspace_id === activeWorkspace?.workspace_id;
		wsSaving = true;
		wsSettingsError = '';
		try {
			const updated = await updateWorkspace(wsSettingsTarget.workspace_id, {
				workspace_name: name
			});
			closeWsSettings();
			if (isActive) {
				goto(`${workspacePath(updated, $workspacesStore)}/`, { replaceState: true });
			}
		} catch (e) {
			wsSettingsError = e instanceof Error ? e.message : 'Failed to rename workspace';
		} finally {
			wsSaving = false;
		}
	}

	async function handleWsDelete() {
		if (!wsSettingsTarget) return;
		if (!confirm(`Delete workspace "${wsSettingsTarget.workspace_name}"? This cannot be undone.`))
			return;
		wsSaving = true;
		wsSettingsError = '';
		try {
			await deleteWorkspace(wsSettingsTarget.workspace_id);
			closeWsSettings();
			const next = $workspacesStore[0];
			if (next) {
				goto(`${workspacePath(next, $workspacesStore)}/`, { replaceState: true });
			} else {
				goto('/', { replaceState: true });
			}
		} catch (e) {
			wsSettingsError = e instanceof Error ? e.message : 'Failed to delete workspace';
		} finally {
			wsSaving = false;
		}
	}

	async function handleCreate(wsId: string) {
		const name = (newTableNames[wsId] ?? '').trim();
		if (!name) return;
		creating = { ...creating, [wsId]: true };
		error = '';
		try {
			await createTable({ table_name: name, workspace_id: wsId });
			newTableNames = { ...newTableNames, [wsId]: '' };
		} catch (e) {
			error = e instanceof Error ? e.message : 'Failed to create table';
		} finally {
			creating = { ...creating, [wsId]: false };
		}
	}

	function openTableSettings(table: Table, e: MouseEvent) {
		e.stopPropagation();
		tableSettingsTarget = table;
		tableRenameValue = table.table_name;
		tableSettingsError = '';
	}

	function closeTableSettings() {
		tableSettingsTarget = null;
		tableRenameValue = '';
		tableSettingsError = '';
	}

	async function handleTableRename() {
		if (!tableSettingsTarget) return;
		const name = tableRenameValue.trim();
		if (!name || name === tableSettingsTarget.table_name) {
			closeTableSettings();
			return;
		}
		const wsId = tableSettingsTarget.workspace_id;
		const duplicate = $tablesStore.some(
			(t) =>
				t.workspace_id === wsId &&
				t.table_name === name &&
				t.table_id !== tableSettingsTarget!.table_id
		);
		if (duplicate) {
			tableSettingsError = `A table named "${name}" already exists in this workspace.`;
			return;
		}
		tableSaving = true;
		tableSettingsError = '';
		try {
			await updateTable(tableSettingsTarget.table_id, { table_name: name });
			closeTableSettings();
		} catch (e) {
			tableSettingsError = e instanceof Error ? e.message : 'Failed to rename table';
		} finally {
			tableSaving = false;
		}
	}

	async function handleTableDelete() {
		if (!tableSettingsTarget) return;
		if (!confirm(`Delete table "${tableSettingsTarget.table_name}"? This cannot be undone.`))
			return;
		tableSaving = true;
		tableSettingsError = '';
		try {
			await deleteTable(tableSettingsTarget.table_id);
			closeTableSettings();
		} catch (e) {
			tableSettingsError = e instanceof Error ? e.message : 'Failed to delete table';
		} finally {
			tableSaving = false;
		}
	}

	async function handlePmTemplate() {
		const name = templateName.trim();
		if (!name || !templateWorkspaceId) return;
		creatingTemplate = true;
		error = '';
		try {
			const table = await createPmTemplate(name, templateWorkspaceId);
			showTemplateModal = false;
			templateName = '';
			navigateToTable(table.workspace_id, table.table_id);
		} catch (e) {
			error = e instanceof Error ? e.message : 'Failed to create template';
		} finally {
			creatingTemplate = false;
		}
	}

	async function handleWorkflowTemplate() {
		const name = workflowName.trim();
		if (!name || !templateWorkspaceId) return;
		creatingTemplate = true;
		error = '';
		try {
			const table = await createFromTemplate('workflow', name, templateWorkspaceId);
			showTemplateModal = false;
			workflowName = '';
			navigateToTable(table.workspace_id, table.table_id);
		} catch (e) {
			error = e instanceof Error ? e.message : 'Failed to create template';
		} finally {
			creatingTemplate = false;
		}
	}

	async function handleCrmTemplate() {
		const name = crmName.trim();
		if (!name || !templateWorkspaceId) return;
		creatingTemplate = true;
		error = '';
		try {
			const table = await createFromTemplate('crm', name, templateWorkspaceId);
			showTemplateModal = false;
			crmName = '';
			navigateToTable(table.workspace_id, table.table_id);
		} catch (e) {
			error = e instanceof Error ? e.message : 'Failed to create template';
		} finally {
			creatingTemplate = false;
		}
	}

	function openTemplateModal(wsId: string) {
		templateWorkspaceId = wsId;
		templateName = '';
		workflowName = '';
		crmName = '';
		showTemplateModal = true;
	}
</script>

<div class="{T.pageBg} min-h-screen p-6">
	<div class="mx-auto max-w-2xl pt-4">
		{#if error}
			<div class="mb-4 rounded-xl bg-red-50 px-4 py-3 text-red-600">{error}</div>
		{/if}

		{#if loading}
			<div class="text-center {T.muted}">Loading...</div>
		{:else if !activeWorkspace}
			<!-- Workspace not found — name may have changed or workspace was deleted -->
			<div class="rounded-3xl {T.cardBg} p-8 text-center shadow-sm">
				<p class="mb-2 font-semibold {T.heading}">Workspace not found</p>
				<p class="mb-4 text-sm {T.muted}">
					"{$page.params.workspace_id}" may have been renamed or deleted.
				</p>
				{#if $workspacesStore.length > 0}
					<p class="mb-3 text-sm {T.muted}">Available workspaces:</p>
					<div class="flex flex-wrap justify-center gap-2">
						{#each $workspacesStore as ws (ws.workspace_id)}
							<a
								href="{workspacePath(ws, $workspacesStore)}/"
								class="rounded-2xl bg-blue-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-blue-700"
							>
								{ws.workspace_name}
							</a>
						{/each}
					</div>
				{/if}
			</div>
		{:else}
			<!-- Workspace tab strip -->
			<div
				data-testid="workspace-tab-strip"
				class="mb-6 flex items-center gap-1 overflow-x-auto pb-1"
			>
				{#each $workspacesStore as ws (ws.workspace_id)}
					<a
						data-testid="workspace-tab-{ws.workspace_id}"
						href="{workspacePath(ws, $workspacesStore)}/"
						class="rounded-2xl px-4 py-2 text-sm font-medium whitespace-nowrap transition {activeWorkspace.workspace_id ===
						ws.workspace_id
							? 'bg-blue-600 text-white'
							: `${T.muted} ${T.hoverBg}`}"
					>
						{ws.workspace_name}
					</a>
				{/each}
				<button
					data-testid="new-workspace-btn"
					onclick={() => (showCreateWorkspace = true)}
					class="rounded-2xl px-4 py-2 text-sm font-medium whitespace-nowrap transition {T.muted} {T.hoverBg}"
				>
					+ New
				</button>
			</div>

			<!-- Active workspace content -->
			<div>
				<!-- Workspace header -->
				<div class="mb-3 flex items-center gap-2">
					<h2 class="text-lg font-bold {T.body}">{activeWorkspace.workspace_name}</h2>
					{#if canOwnWorkspace}
						<button
							data-testid="home-workspace-members-{activeWorkspace.workspace_id}"
							onclick={() =>
								navigate(`${workspacePath(activeWorkspace, $workspacesStore)}/members`)}
							class="rounded-lg p-1 {T.muted} transition {T.hoverBg}"
							aria-label="Workspace members"
							title="Workspace members"
						>
							<svg class="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
								<path
									stroke-linecap="round"
									stroke-linejoin="round"
									stroke-width="2"
									d="M17 20h5v-2a3 3 0 00-5.356-1.857M17 20H7m10 0v-2c0-.656-.126-1.283-.356-1.857M7 20H2v-2a3 3 0 015.356-1.857M7 20v-2c0-.656.126-1.283.356-1.857m0 0a5.002 5.002 0 019.288 0M15 7a3 3 0 11-6 0 3 3 0 016 0z"
								/>
							</svg>
						</button>
						<button
							data-testid="ws-settings-btn"
							onclick={(e) => openWsSettings(activeWorkspace, e)}
							class="rounded-lg p-1 {T.muted} transition {T.hoverBg}"
							aria-label="Workspace settings"
							title="Workspace settings"
						>
							<svg class="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
								<path
									stroke-linecap="round"
									stroke-linejoin="round"
									stroke-width="2"
									d="M10.325 4.317c.426-1.756 2.924-1.756 3.35 0a1.724 1.724 0 002.573 1.066c1.543-.94 3.31.826 2.37 2.37a1.724 1.724 0 001.065 2.572c1.756.426 1.756 2.924 0 3.35a1.724 1.724 0 00-1.066 2.573c.94 1.543-.826 3.31-2.37 2.37a1.724 1.724 0 00-2.572 1.065c-.426 1.756-2.924 1.756-3.35 0a1.724 1.724 0 00-2.573-1.066c-1.543.94-3.31-.826-2.37-2.37a1.724 1.724 0 00-1.065-2.572c-1.756-.426-1.756-2.924 0-3.35a1.724 1.724 0 001.066-2.573c-.94-1.543.826-3.31 2.37-2.37.996.608 2.296.07 2.572-1.065z"
								/>
								<path
									stroke-linecap="round"
									stroke-linejoin="round"
									stroke-width="2"
									d="M15 12a3 3 0 11-6 0 3 3 0 016 0z"
								/>
							</svg>
						</button>
					{/if}
				</div>

				{#if canWriteWorkspace}
					<div class="mb-3 flex gap-2">
						<input
							type="text"
							data-testid="create-table-name-input"
							bind:value={newTableNames[activeWorkspace.workspace_id]}
							onkeydown={(e) => {
								if (e.key === 'Enter') handleCreate(activeWorkspace.workspace_id);
							}}
							placeholder="New table name..."
							class="flex-1 rounded-2xl border-2 {T.inputBorder} {T.inputBg} px-4 py-2.5 {T.body} {T.placeholder} {T.inputFocusBorder} focus:outline-none"
						/>
						<button
							data-testid="create-table-submit"
							onclick={() => handleCreate(activeWorkspace.workspace_id)}
							disabled={creating[activeWorkspace.workspace_id] ||
								!(newTableNames[activeWorkspace.workspace_id] ?? '').trim()}
							class="rounded-2xl bg-blue-600 px-5 py-2.5 font-semibold text-white transition hover:bg-blue-700 disabled:opacity-50"
						>
							{creating[activeWorkspace.workspace_id] ? 'Creating...' : 'Create'}
						</button>
						<button
							data-testid="create-table-from-template-btn"
							onclick={() => openTemplateModal(activeWorkspace.workspace_id)}
							class="rounded-2xl border-2 {T.badgeBorder} {T.cardBg} px-4 py-2.5 font-semibold {T.badgeText} transition {T.hoverBg}"
						>
							From Template
						</button>
					</div>
				{/if}

				<!-- Tables -->
				{#if activeTables.length === 0}
					<div class="rounded-2xl {T.cardBg} px-4 py-4 text-center text-sm {T.muted} shadow-sm">
						No tables yet.
					</div>
				{:else}
					<div class="space-y-2">
						{#each activeTables as table (table.table_id)}
							<div
								data-testid="table-card-{table.table_id}"
								onclick={() => navigateToTable(activeWorkspace.workspace_id, table.table_id)}
								role="button"
								tabindex="0"
								onkeydown={(e) => {
									if (e.key === 'Enter')
										navigateToTable(activeWorkspace.workspace_id, table.table_id);
								}}
								class="flex cursor-pointer items-center gap-3 rounded-2xl {T.cardBg} px-4 py-4 shadow-sm transition {T.hoverBg}"
							>
								<span class="flex-1 text-left font-medium {T.body}">
									{table.table_name}
								</span>
								{#if canWriteWorkspace}
									<button
										data-testid="table-settings-btn-{table.table_id}"
										onclick={(e) => openTableSettings(table, e)}
										class="rounded-xl p-2 {T.muted} transition {T.hoverBg}"
										aria-label="Table settings"
										title="Table settings"
									>
										<svg class="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
											<path
												stroke-linecap="round"
												stroke-linejoin="round"
												stroke-width="2"
												d="M10.325 4.317c.426-1.756 2.924-1.756 3.35 0a1.724 1.724 0 002.573 1.066c1.543-.94 3.31.826 2.37 2.37a1.724 1.724 0 001.065 2.572c1.756.426 1.756 2.924 0 3.35a1.724 1.724 0 00-1.066 2.573c.94 1.543-.826 3.31-2.37 2.37a1.724 1.724 0 00-2.572 1.065c-.426 1.756-2.924 1.756-3.35 0a1.724 1.724 0 00-2.573-1.066c-1.543.94-3.31-.826-2.37-2.37a1.724 1.724 0 00-1.065-2.572c-1.756-.426-1.756-2.924 0-3.35a1.724 1.724 0 001.066-2.573c-.94-1.543.826-3.31 2.37-2.37.996.608 2.296.07 2.572-1.065z"
											/>
											<path
												stroke-linecap="round"
												stroke-linejoin="round"
												stroke-width="2"
												d="M15 12a3 3 0 11-6 0 3 3 0 016 0z"
											/>
										</svg>
									</button>
								{/if}
							</div>
						{/each}
					</div>
				{/if}
			</div>
		{/if}
	</div>
</div>

<!-- Create Workspace Modal -->
{#if showCreateWorkspace}
	<CreateWorkspaceModal
		onClose={() => (showCreateWorkspace = false)}
		onCreated={(ws) => {
			showCreateWorkspace = false;
			goto(`${workspacePath(ws, $workspacesStore)}/`);
		}}
	/>
{/if}

<!-- Table Settings Dialog -->
{#if tableSettingsTarget}
	<div
		class="fixed inset-0 z-50 flex items-center justify-center bg-black/40"
		onclick={closeTableSettings}
		role="dialog"
		aria-modal="true"
	>
		<div
			class="w-full max-w-sm rounded-3xl {T.cardBg} p-6 shadow-xl"
			onclick={(e) => e.stopPropagation()}
		>
			<h2 class="mb-4 text-lg font-bold {T.heading}">Table Settings</h2>

			<div class="mb-4">
				<label class="mb-1 block text-sm font-medium {T.body}" for="table-rename-input">Name</label>
				<input
					id="table-rename-input"
					data-testid="table-rename-input"
					type="text"
					bind:value={tableRenameValue}
					onkeydown={(e) => {
						if (e.key === 'Enter') handleTableRename();
						if (e.key === 'Escape') closeTableSettings();
					}}
					class="w-full rounded-xl border-2 {T.inputBorder} {T.inputBg} px-3 py-2 {T.body} {T.inputFocusBorder} focus:outline-none"
				/>
			</div>

			{#if tableSettingsError}
				<div
					data-testid="table-settings-error"
					class="mb-3 rounded-xl bg-red-50 px-3 py-2 text-sm text-red-600"
				>
					{tableSettingsError}
				</div>
			{/if}

			<div class="flex items-center justify-between gap-2">
				<button
					data-testid="table-delete-btn"
					onclick={handleTableDelete}
					disabled={tableSaving}
					class="rounded-xl px-3 py-2 text-sm font-medium text-red-600 hover:bg-red-50 disabled:opacity-50"
				>
					Delete table
				</button>
				<div class="flex gap-2">
					<button
						onclick={closeTableSettings}
						class="rounded-xl px-4 py-2 text-sm {T.muted} {T.hoverBg}"
					>
						Cancel
					</button>
					<button
						data-testid="table-rename-save-btn"
						onclick={handleTableRename}
						disabled={tableSaving || !tableRenameValue.trim()}
						class="rounded-xl bg-blue-600 px-4 py-2 text-sm font-semibold text-white hover:bg-blue-700 disabled:opacity-50"
					>
						{tableSaving ? 'Saving...' : 'Save'}
					</button>
				</div>
			</div>
		</div>
	</div>
{/if}

<!-- Workspace Settings Dialog -->
{#if wsSettingsTarget}
	<div
		class="fixed inset-0 z-50 flex items-center justify-center bg-black/40"
		onclick={closeWsSettings}
		role="dialog"
		aria-modal="true"
	>
		<div
			class="w-full max-w-sm rounded-3xl {T.cardBg} p-6 shadow-xl"
			onclick={(e) => e.stopPropagation()}
		>
			<h2 class="mb-4 text-lg font-bold {T.heading}">Workspace Settings</h2>

			<div class="mb-4">
				<label class="mb-1 block text-sm font-medium {T.body}" for="ws-rename-input">Name</label>
				<input
					id="ws-rename-input"
					data-testid="ws-rename-input"
					type="text"
					bind:value={wsRenameValue}
					onkeydown={(e) => {
						if (e.key === 'Enter') handleWsRename();
						if (e.key === 'Escape') closeWsSettings();
					}}
					class="w-full rounded-xl border-2 {T.inputBorder} {T.inputBg} px-3 py-2 {T.body} {T.inputFocusBorder} focus:outline-none"
				/>
			</div>

			{#if wsSettingsError}
				<div
					data-testid="ws-settings-error"
					class="mb-3 rounded-xl bg-red-50 px-3 py-2 text-sm text-red-600"
				>
					{wsSettingsError}
				</div>
			{/if}

			<div class="flex items-center justify-between gap-2">
				<button
					onclick={handleWsDelete}
					disabled={wsSaving}
					class="rounded-xl px-3 py-2 text-sm font-medium text-red-600 hover:bg-red-50 disabled:opacity-50"
				>
					Delete workspace
				</button>
				<div class="flex gap-2">
					<button
						data-testid="ws-settings-cancel"
						onclick={closeWsSettings}
						class="rounded-xl px-4 py-2 text-sm {T.muted} {T.hoverBg}"
					>
						Cancel
					</button>
					<button
						data-testid="ws-settings-save"
						onclick={handleWsRename}
						disabled={wsSaving || !wsRenameValue.trim()}
						class="rounded-xl bg-blue-600 px-4 py-2 text-sm font-semibold text-white hover:bg-blue-700 disabled:opacity-50"
					>
						{wsSaving ? 'Saving...' : 'Save'}
					</button>
				</div>
			</div>
		</div>
	</div>
{/if}

<!-- Template Gallery Modal -->
{#if showTemplateModal}
	<div
		class="fixed inset-0 z-50 flex items-center justify-center bg-black/40"
		onclick={() => (showTemplateModal = false)}
		role="dialog"
		aria-modal="true"
	>
		<div
			class="w-full max-w-md rounded-3xl {T.cardBg} p-6 shadow-xl"
			onclick={(e) => e.stopPropagation()}
		>
			<h2 class="mb-4 text-xl font-bold {T.heading}">New from Template</h2>

			<!-- PM Project Option -->
			<div class="mb-5 rounded-2xl border-2 {T.badgeBorder} {T.badgeBg} p-4">
				<div class="mb-1 flex items-center gap-2">
					<span class="text-lg">📋</span>
					<span class="font-semibold {T.badgeText}">PM Project</span>
				</div>
				<p class="mb-3 text-sm {T.badgeText}">
					Project management with Key, Title, Status, Priority, Assignee, dates, and Sprint Board +
					Roadmap views.
				</p>
				<div class="flex gap-2">
					<input
						type="text"
						bind:value={templateName}
						data-testid="pm-template-name-input"
						placeholder="Project name..."
						class="flex-1 rounded-xl border-2 {T.inputBorder} {T.inputBg} px-3 py-2 {T.body} {T.placeholder} {T.inputFocusBorder} focus:outline-none"
					/>
					<button
						data-testid="pm-template-submit"
						onclick={handlePmTemplate}
						disabled={creatingTemplate || !templateName.trim()}
						class="rounded-xl {T.buttonGradient} px-4 py-2 text-sm font-semibold text-white transition hover:opacity-90 disabled:opacity-50"
					>
						{creatingTemplate ? '...' : 'Create'}
					</button>
				</div>
			</div>

			<!-- CRM Option -->
			<div class="mb-5 rounded-2xl border-2 {T.badgeBorder} {T.badgeBg} p-4">
				<div class="mb-1 flex items-center gap-2">
					<span class="text-lg">🤝</span>
					<span class="font-semibold {T.badgeText}">CRM</span>
				</div>
				<p class="mb-3 text-sm {T.badgeText}">
					Deals with Stage, Value, Owner and close date, a Pipeline board and a Sales Dashboard.
				</p>
				<div class="flex gap-2">
					<input
						type="text"
						bind:value={crmName}
						data-testid="crm-template-name-input"
						placeholder="CRM name..."
						class="flex-1 rounded-xl border-2 {T.inputBorder} {T.inputBg} px-3 py-2 {T.body} {T.placeholder} {T.inputFocusBorder} focus:outline-none"
					/>
					<button
						data-testid="crm-template-submit"
						onclick={handleCrmTemplate}
						disabled={creatingTemplate || !crmName.trim()}
						class="rounded-xl {T.buttonGradient} px-4 py-2 text-sm font-semibold text-white transition hover:opacity-90 disabled:opacity-50"
					>
						{creatingTemplate ? '...' : 'Create'}
					</button>
				</div>
			</div>

			<!-- Workflow Option -->
			<div class="mb-5 rounded-2xl border-2 {T.badgeBorder} {T.badgeBg} p-4">
				<div class="mb-1 flex items-center gap-2">
					<span class="text-lg">🔀</span>
					<span class="font-semibold {T.badgeText}">Workflow</span>
				</div>
				<p class="mb-3 text-sm {T.badgeText}">
					Workflow graph with nodes (START, STEP, TOOL, CONDITION), edges, subgraphs, and a visual
					Workflow view.
				</p>
				<div class="flex gap-2">
					<input
						type="text"
						bind:value={workflowName}
						data-testid="workflow-template-name-input"
						placeholder="Workflow name..."
						class="flex-1 rounded-xl border-2 {T.inputBorder} {T.inputBg} px-3 py-2 {T.body} {T.placeholder} {T.inputFocusBorder} focus:outline-none"
					/>
					<button
						data-testid="workflow-template-submit"
						onclick={handleWorkflowTemplate}
						disabled={creatingTemplate || !workflowName.trim()}
						class="rounded-xl {T.buttonGradient} px-4 py-2 text-sm font-semibold text-white transition hover:opacity-90 disabled:opacity-50"
					>
						{creatingTemplate ? '...' : 'Create'}
					</button>
				</div>
			</div>

			<div class="flex justify-end">
				<button
					onclick={() => (showTemplateModal = false)}
					class="rounded-2xl px-4 py-2 {T.muted} {T.hoverBg}"
				>
					Cancel
				</button>
			</div>
		</div>
	</div>
{/if}
