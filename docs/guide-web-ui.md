# Converse: the web pages

## Talk (`/`)

Enter a username and, when the service has an admin password, a token. Press **Start** and allow the microphone. Speak;
the reply plays while you listen, and talking over it interrupts it. Use headphones.

The microphone only works on `localhost` or https, and not inside a frame that does not allow it. From ServiceHub, open
the page in a new tab if the browser refuses.

## Tool servers (`/tools`)

Enter the admin password. Add an MCP server by name and address, with its token when it asks for one. A new server has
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
