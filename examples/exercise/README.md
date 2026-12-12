# First team exercise

Use a disposable clone and a fresh dashboard project named Availability Exercise. Copy this directory's sample files into a small shared Git repository if the team does not already have a scratch repository. Each person works in a separate clone. The initial sample runs on Python 3.12+ and opens directly in a browser.

## Vihaan

Record this interface contract in the project and create the two tasks below. Record who owns the contract and how a change to it is accepted.

The HTTP endpoint `GET /api/availability` returns status 200 and JSON `{"available": true}`. The availability page shows “Available” for true and “Unavailable” for false. Fetch failures show “Could not check availability.” Serve both from the same origin.

| Owner | Branch | Objective | Acceptance |
| --- | --- | --- | --- |
| Bryce | `exercise/availability-api` | Add the endpoint in `server.py` | A request returns HTTP 200 and a JSON boolean |
| Nicholas | `exercise/availability-page` | Add visible status and error handling in `index.html` | True, false, and a failed request produce the three agreed messages |

## Bryce and Nicholas

Start from the same base commit, claim only your assigned work, and record the base commit and branch in the task. Nicholas sends Bryce an MCP clarification about the JSON value type. Bryce acknowledges it and replies with the confirmed contract using the original message ID.

Run `python3 server.py` from the exercise directory and open `http://127.0.0.1:8400/`. After the backend change, run `curl --fail-with-body http://127.0.0.1:8400/api/availability`. For the frontend change, verify both booleans and the error path locally with browser request interception or a temporary fixture that you leave out of the commit.

Record actual command results and commit IDs. If the shared repository owner authorizes pushing the exercise branches, push to the distinct branches and record the remote links. Otherwise share the commit references as local observations. Move each task to review and let Vihaan record the milestone decision after inspecting both changes. Bryce coordinates the integration.

## Coordinator checks

1. Refresh the dashboard and confirm that the two tasks, decision, message, separate reply, and handoff evidence still appear.
2. If Bryce uses runner mode, disconnect it, observe the heartbeat go stale, and reconnect the same checkout. Keep the task owner until the state is reconciled.
3. Pause global dispatch. Confirm any active turn retains its state and that a subsequent instruction stays queued until dispatch resumes.
4. Record which machines and native clients actually participated.
