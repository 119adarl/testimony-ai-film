# Front‑End Architecture

The testimony‑to‑film platform requires a user interface that allows
curators, editors and end users to interact with projects at every
stage.  This document proposes a front‑end architecture and
technology stack supporting transcript upload, scene editing,
previewing, tone adjustments and QA review.

## Technology Stack

* **Framework**: **React** with **Next.js** provides server‑side
  rendering, API routes and a rich component ecosystem.  It allows
  building a multi‑page application while preserving good SEO for
  public film listings.
* **State Management**: **Redux Toolkit** or **Zustand** for
  predictable state and asynchronous actions (e.g. polling job
  status).  Use React Context for global settings like theme and
  language.
* **UI Components**: **Material‑UI (MUI)** or **Chakra UI** offers
  accessible, responsive components.  Combine with custom
  components for timeline editing and tone sliders.
* **Media Playback**: Use **React Player** or native HTML5 `<video>`
  and `<audio>` elements for previewing images, audio and final
  films.  For waveform displays, integrate **wavesurfer.js**.
* **Authentication**: Integrate with the backend via JWT or
  sessions (e.g. NextAuth).  Ensure role‑based access controls for
  curators, editors and general users.
* **API Client**: Use **Axios** or the Fetch API to interact with
  the REST endpoints defined in `api/openapi.yaml`.  Encapsulate
  API calls in a service layer.
* **Styling**: Use CSS‑in‑JS (Emotion, MUI) or Tailwind CSS for
  quick iteration.  Support dark mode and RTL languages for
  multilingual expansion.

## Key Screens & Components

1. **Dashboard** – Lists existing projects with status indicators
   (e.g. planning, assets_gen, ethical_review, published).  Allows
   creating new projects.

2. **Transcript Upload Form** – A form to upload or paste a
   transcript.  Requires archive metadata (source, speaker, year)
   and style selection.  Submits to `/projects` and then to
   `/projects/{id}/transcript`.

3. **Scene Editor** – Displays a list of scenes from the current
   FilmSpec.  Each row includes:
   - Narration text (read‑only or editable during corrections)
   - Visual prompt (editable for designers)
   - Tone slider (maps to values in `tone_mapping.yaml`)
   - Buttons to regenerate a specific scene’s image or audio
   - Preview of image and waveform of narration

4. **Visual Preview Modal** – When a user clicks a scene, open a
   modal showing the generated image, with the option to zoom or
   view different LoRA style variations.

5. **Tone Adjustment Sliders** – Horizontal sliders mapping the
   emotional tone (e.g. somber→upbeat) to numeric parameters used
   by the TTS system.  Changes update the FilmSpec and queue an
   audio regeneration.

6. **QA Review Interface** – For reviewers to approve or reject
   scenes and record comments.  Displays automated QA reports and
   ethical flags.  Provides an action to loop back to planning or
   assets generation.

7. **Notification Panel** – Shows real‑time status updates for
   queued tasks (batch processing, generation progress) using
   WebSockets or server‑sent events.

## Data Flow

1. User uploads transcript → API responds with project ID and
   initial FilmSpec.  UI routes to Scene Editor.
2. UI polls `/projects/{id}` or subscribes to WebSocket updates to
   display progress.
3. Editing prompts, tones or scenes triggers calls to
   `/projects/{id}/corrections`, which enqueues regeneration tasks.
4. Once the film is generated and approved, the UI shows a
   download/streaming link via `/projects/{id}/film`.

This modular architecture enables collaboration between curators,
designers and reviewers while providing an intuitive workflow for
creating animated testimony films.
