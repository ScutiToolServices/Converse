# Converse: the web pages

## Admin setup

Open `http://127.0.0.1:29405/admin/` and enter the `Admin setup code` from the startup log to set the first password. For Docker, read the log with `docker compose logs converse`. Keep the code private. Then sign in with the password you set.

The password hash lives in `admin.db` beside the caller token store. Keep the state folder or Docker volume when upgrading. Upgrading from 2.x requires setup once; existing tokens, settings, connections and files stay in place.

To run `reset-password` on Windows, choose **Reset the admin password** in `run.bat` (`run.bat reset`). For a running Docker service, select Docker in the reset menu or run this in its Compose directory:

```bash
docker compose exec converse python -m scuti_converse.service.reset_password
```

Reload `/admin/` and enter the new setup code from the command output. This clears only the admin password. If the service restarts before setup completes, use the latest code from the startup log instead.

`/api` and `/mcp` stay closed until setup is complete. Then each caller must send a token from **Access tokens** in `X-Internal-Token`, even on loopback. `/health` does not need a token.

## Talk (`/`)

Enter a username and a token. Press **Start** and allow the microphone. Speak;
the reply plays while you listen, and talking over it interrupts it. Use headphones.

The microphone only works on `localhost` or https, and not inside a frame that does not allow it. From ServiceHub, open
the page in a new tab if the browser refuses.

## Tool servers (`/tools`)

Enter the admin password set at first run on `/admin/`. Add an MCP server by name and address, with its token when it asks for one. A new server has
no tools ticked; tick the ones the agent may call. A tick applies from the next turn. At most 10 servers.

Changing a server's address drops its saved token, so enter it again. Adding an existing name again clears its ticks.

## Admin (`/admin/`)

| Page | What you do there |
|---|---|
| Overview | See status, and **Download** the three built-in models |
| Model connections | Point a job at LocalRouter (or compatible), OpenAI or Anthropic, or leave it built-in |
| Access tokens | Make and revoke one token per caller |
| Runtime & settings | Voice, system prompt, limits and the voice detector |
| Usage | Conversations per username since the last restart |

For OpenAI and Anthropic, give the model name and your API key; leave the address blank for their own. A change to a
model connection applies to the next conversation.
