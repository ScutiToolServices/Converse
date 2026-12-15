# Converse: Docker on a deployment machine

## 1. Publish the code (from your PC)

Commit and push `main`, then `run.bat`, **Deploy**. Publish copies the deploy files to the `live` branch; push `.env`
copies yours over ssh. Your target goes in the git-ignored `tools\deploy.local.ini` (copy
`tools\deploy.local.example.ini`).

## 2. First time on the machine

```bash
git clone -b live https://github.com/ScutiToolServices/Converse.git
cd Converse
docker compose up -d --build
```

Settings are listed in [guide-docker-same-device.md](guide-docker-same-device.md#settings). A browser on another
machine gets the microphone only over https, so put the service behind an https proxy.

Complete [admin setup](guide-web-ui.md#admin-setup) with the code from the container log.

## Updating

`git pull`, then the same `docker compose` command.

## Releases

One `VERSION` (matching `pyproject.toml`) covers the package and the service. `run.bat`, **Publish a release** builds the
wheel and the service ZIP as a dry run, asks, then publishes them to a GitHub Release and moves the `release` branch.
It needs committed and pushed `main`, `uv` and a signed-in `gh`.
