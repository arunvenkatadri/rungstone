# Rungstone privacy policy

Last updated: 2026-12-17

Rungstone is an open-source plugin for AI coding assistants (Claude, Codex and Grok). It is published by
Arun Venkatadri. This page explains what happens to your data when you use it.

## What Rungstone itself collects

Nothing. Rungstone has no servers, accounts, analytics or telemetry. Its scripts run on your computer,
read the files you give them, and write results to your project folder (`.rungstone/`, `out/` and
`export/`). The scripts make no network calls. The one exception is the optional historian connector
in the full edition of the Claude plugin (not the directory edition), which stays off unless you
configure it, and then only queries the historian you point it at.

The skills-only edition in the Claude plugin directory has no scripts at all: the assistant reads only
the files you give it and writes results only where you ask.

The workbench is a local web page served from your own computer on `127.0.0.1`. It is not reachable
from other machines and sends nothing anywhere.

## What your AI assistant receives

Rungstone runs inside your AI assistant. Any file content, script output or report that the assistant
reads becomes part of your conversation and is processed by the assistant's provider under the terms
of your plan:

- in Claude (Claude Code, claude.ai): Anthropic
- in Claude through Amazon Bedrock or Google Cloud Vertex AI: Amazon (AWS) or Google Cloud
- in Codex or ChatGPT: OpenAI
- in Grok: xAI

The AI model runs on the provider's servers, not on your computer, so Rungstone is not suitable where
policy says PLC logic or plant data may not leave the site. Rungstone does not control or receive that
data, and makes no promise about how any provider handles, keeps or uses it; that depends on your plan
and its terms, which you need to check. Before you use Rungstone on a project, check that
sharing it with your assistant's provider is allowed by your customer contracts, NDAs, site rules and
any export-control obligations. If it isn't, don't load those files.

## Contact

Questions about this policy: open an issue at https://github.com/arunvenkatadri/rungstone/issues.
