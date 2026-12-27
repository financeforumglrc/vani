# Deep 0.53 · Long tasks and voice control

## Review a long task

1. In **Remote-only mode**, use **Show Deep** in the tray or **Phone & sync → Show Deep UI** in the dashboard first. Remote-only ignores PC mic commands and disables the main hotkeys.
2. Say **“Hey Deep, I want to do a long task”** or **“Hey Agent, start a long task”**. You can also use **Ctrl+Alt+T → Long task**. Type an optional brief in the bar before clicking. The paired phone and dashboard can request the PC window using **long task: compare my report outlines**.
3. Speak while the window is active. Sentences append to the brief. Edit the brief and five steps directly. **Shift+Enter** inserts a line. **Rebuild locally** regenerates the cards, replacing manual edits. **Refine with Deep** sends the brief to the verified Deep model for a text-only rewrite. A late response cannot overwrite subsequent edits.
4. Choose a team provider. For live research, files or app actions, check **Allow Deep PC tools at step 4**. Otherwise the team returns text.
5. Press **Enter** in an editor, click **Proceed** or say **“Okay proceed now”**. Voice approval requires the active window and the revision seen when speech began. An enrolled voiceprint is checked when required. A phone command or casual “yes” cannot approve the plan.
6. Inspect progress and select a team member for their output. **Stop task** targets this run. **Ctrl+Alt+X** or double **Esc** stops all jobs. Closing the window during a run leaves the approved job active. Reopen **Long task** to see it while it runs. Completed answers appear in task history.

![A reviewed school-bag checklist with a custom Designer instruction](deep-long-task.png)

## Execution

```mermaid
flowchart LR
  Brief[Speech or text] --> Draft[Local draft]
  Draft --> Review{Approve revision?}
  Review -->|Edit| Draft
  Review -->|Cancel| End[Close]
  Review -->|Proceed| A[1 Coordinator]
  A --> B[2 Analyst]
  A --> C[3 Designer]
  B --> D[4 Builder]
  C --> D
  D --> E[5 Reviewer]
  E --> F[Deliverable and review]
```

The initial local draft adapts to coding, research and explicit sequences. Other tasks use a general structure. Each card becomes an instruction for a separate model call. The two specialists share the coordinator's result and run concurrently. Only the optional PC builder uses Deep's tool loop. A model review can miss errors. Verify important external outcomes.

Approval freezes one revision and routes it through the normal worker pool. Stop prevents later phases from starting. An in-flight network call can still finish. Already applied changes remain. Reviewed teams never auto-restart as ordinary commands. Existing single-agent checkpoints remain available.

## Providers and cost

| Selection | How it runs | Limits |
|---|---|---|
| Deep | Brain routes filtered by the zero-cost policy. Offline mode uses a loopback Ollama server. | Supported OpenCode Go endpoint and models, explicitly verified free providers, or local inference. |
| Codex | Install Codex CLI and sign in with ChatGPT. Deep checks account limits and runs [Codex exec](https://developers.openai.com/codex/noninteractive/) in a temporary directory, read-only and ephemeral. | Requires a compatible CLI and eligible included usage. Unknown limits, exhausted windows and reported credit balances block the request. See [Codex plan usage](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan). |
| Antigravity | Sign in interactively through Google's agy CLI. Deep sends [one streaming JSON request](https://antigravity.google/docs/cli/headless/) per role with plan mode, strict permissions and sandbox requested. | The session turns off AI credit overages. See [Google's quota rules](https://antigravity.google/docs/plans/) and [CLI permissions](https://antigravity.google/docs/cli/reference/). An IDE installation alone may lack the CLI. |

The adapters use normal CLI sign-in. Deep does not extract account tokens or pass separate API keys into these child processes. Each service has its own eligibility, billing and retention rules. Check organization-managed limits separately. A team normally uses five model turns, or four plus Deep's own tool calls for the PC builder. The chosen service receives the brief and relevant previous outputs, potentially including PC results. Avoid entering secrets. Speech recognition and voice output still follow existing Deep settings.

## Skydive features and Deep's implementation

This comparison uses OpenAI's [overview](https://openai.com/index/meet-skydive/), [feature guide](https://learn.chatgpt.com/docs/features/skydive), [Windows and Mac help](https://help.openai.com/en/articles/20001745-using-skydive-on-mac-and-windows) and [safety description](https://deploymentsafety.openai.com/gpt-6-1-terra/introducing-skydive). Public documentation describes product behavior and parts of the architecture. The full internal inference service and safety stack are proprietary.

| Capability | Documented Skydive behavior | Deep implementation and limits |
|---|---|---|
| Open from any app | Desktop shortcut or launcher | Tray and configurable shortcuts. Ctrl+Alt+T opens the floating bar with Voice, Long task, Send and Stop. |
| Voice and typing | Change direction during work | Gemini Live accepts typed steering during voice. Other modes route recognized speech and typed jobs locally. Approved team instructions stay frozen. Stop and review again to change scope. |
| Streaming audio | Model receives live speech | Gemini Live conversation streams speech. Hybrid streams awake speech for transcription and checks the wake name locally while asleep. Local mode uses Whisper. |
| Live screen | Video continues through actions | Optional Live screen streamer samples JPEG frames, compares tiles, adjusts frequency on movement and skips idle or private screens. Hybrid and local voice do not automatically stream the desktop. |
| Act during speech | Some actions start before a sentence ends | Hybrid can start checking short site requests during the silence window. Delivery waits for end of speech. Resumed speech invalidates the early result. |
| Browser and apps | Navigate, click, scroll and type | Chrome Bridge, Playwright, UI Automation and the desktop tool loop. Logins, payments and certain site actions still require the user. |
| Point and explain | Indicate where controls are | Local OCR, numbered targets, drawings, notes and walkthroughs. Ctrl+Alt+S captures the foreground window on request. |
| Human takeover | User input can interrupt control | The cursor ring checks pointer movement and Windows' last-input timestamp. It records no typed characters. The pause protects vision clicks and scrolls. Independent browser and API calls may continue. |
| Stop and reset | Separate controls for work and listening | Stop and double Esc cancel jobs. Sleep leaves local wake detection available. Remote-only ignores mic commands. Session reset and screen-sharing controls remain independent. |
| Preferences | Shortcut, instructions, speed and focus | Custom instructions, pacing and Brain settings remain. Private Skydive speed tiers and focus behavior are not available through these CLIs. |
| Sensitive actions | Real-time checks before actions and responses | Trust Center, owner checks, voiceprint and action confirmation are separate from the plan gate. Deep uses different safeguards. |
| Memory and privacy | Product-specific controls | Local history, lessons and privacy filters. Optional sync and each provider have independent retention behavior. No shared Skydive memory. |
| Account limits | Plan and workspace allowances | Each CLI uses its own account. There is no combined allowance meter or general Skydive API access through a subscription. |

## Voice timing

After a completed named site request, voice uses the phone command queue directly, removing a second 0.9-second collection pause. Other sentences retain the normal pause. One delivery point chooses between local and streaming results so a delayed response cannot reopen a tab. Last voiced block to dispatch excludes browser launch, network and page load time. CPU load, room noise and model readiness still matter.
