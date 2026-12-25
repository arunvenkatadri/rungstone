# Use Rungstone with Claude Code on your own Amazon Bedrock account

Claude Code can send its model requests to Amazon Bedrock in your company's AWS account instead of to
Anthropic. This page covers how to set that up with Rungstone loaded, what changes, and where your data goes.

**Test status (2026-12-22): Rungstone has not yet been run in this setup.** The steps below come from
Claude Code's and AWS's own documentation, read on 2026-12-22. A test run on the repository's fixtures is
planned; until it is done, treat this setup as untested, and this page will be updated with what was run,
on which date, and what worked.

## Before you start

- An AWS account where your company is allowed to use Amazon Bedrock, and access to at least one Claude
  model in it. In Bedrock, a model your account has not used before may need a one-time agreement or use-case
  form; your AWS administrator decides that.
- Permissions for the identity Claude Code will use. Claude Code's Bedrock page lists
  `bedrock:InvokeModel`, `bedrock:InvokeModelWithResponseStream`, `bedrock:ListInferenceProfiles` and
  `bedrock:GetInferenceProfile`, plus `aws-marketplace:ViewSubscriptions` and `aws-marketplace:Subscribe`
  when called through Bedrock ([Claude Code on Amazon Bedrock][cc-bedrock]).
- Claude Code and the AWS CLI on your computer. Rungstone itself needs Python 3.9+ as usual.

## Setup

1. **Sign in to AWS** the way your company does it. Claude Code "uses the default AWS SDK credential chain"
   ([Claude Code on Amazon Bedrock][cc-bedrock]): an AWS profile (including SSO), access keys in the
   environment, or a Bedrock API key. With an SSO profile:

   ```
   aws sso login --profile your-profile
   export AWS_PROFILE=your-profile
   ```

2. **Turn on Bedrock in Claude Code:**

   ```
   export CLAUDE_CODE_USE_BEDROCK=1
   ```

   Claude Code's setup wizard does the same and stores the values in the `env` block of your user settings
   (run `claude`, pick "3rd-party platform", then "Amazon Bedrock"; `/setup-bedrock` reopens it).

3. **Region.** "You only need to set `AWS_REGION` to override your AWS profile's region or when your profile
   has no region" ([Claude Code on Amazon Bedrock][cc-bedrock]). The region decides which inference profile
   prefix Claude Code uses: `us.` for `us-*` regions, `eu.` for `eu-*`, `apac.` for `ap-*`, and `global.` for
   the rest, unless you set `ANTHROPIC_BEDROCK_REGION_PREFIX`. This matters for where your data is processed:
   see [Where your data goes](#where-your-data-goes).

4. **Pick the models your account can use.** Without a choice, Claude Code's Bedrock page names Opus 5.6 as
   the primary model and Sonnet 5.6 for background tasks (for example `us.anthropic.claude-opus-5-6`). If those
   are not enabled in your account, pin models that are, for example:

   ```
   export ANTHROPIC_MODEL='us.anthropic.claude-sonnet-5'
   export ANTHROPIC_DEFAULT_HAIKU_MODEL='us.anthropic.claude-haiku-4-5-20251001-v1:0'
   ```

   Your AWS administrator can list what is enabled with `aws bedrock list-inference-profiles`. The choice of
   model also changes how AWS keeps your data (see below).

5. **Load Rungstone** exactly as in the README's [Install](../README.md#install) section: the plugin is the
   same; only where the model runs changes. Loading it from GitHub (`/plugin marketplace add`) downloads the
   plugin from GitHub, not through Bedrock.

6. **Check** with `/status` in Claude Code: it shows the provider and the region in use.

## What is different from the normal setup

From Claude Code's own pages:

- "the `/logout` command is unavailable since authentication is handled through AWS credentials"
  ([Claude Code on Amazon Bedrock][cc-bedrock]).
- "The WebSearch tool is not available on Amazon Bedrock" ([Claude Code on Amazon Bedrock][cc-bedrock]).
  Rungstone's skills and commands do not use web search.
- "Prompt caching may not be available in all Amazon Bedrock regions" ([Claude Code on Amazon
  Bedrock][cc-bedrock]).
- Error reporting, telemetry and bug reporting are off by default on Bedrock; `/feedback` writes a local file
  instead of sending it ([Data usage][cc-data]). Details under Where your data goes.

Rungstone's own commands, skills and scripts have no Bedrock-specific code. Whether every `/rungstone:*`
command behaves the same on Bedrock has not been tested yet (see Test status above).

## Where your data goes

This follows the [Where your data goes](../README.md#where-your-data-goes) note in the README; only the
provider changes.

**On your machine.** Your exported project files and the files Rungstone writes (`.rungstone/`, `out/`,
`export/`), apart from the parts the assistant reads, which go to Amazon Bedrock (below). Rungstone's own
scripts run locally on the files you give them and make no network calls.

**Sent to Amazon Bedrock in your AWS account.** Everything you type, and any file content, script output or
report the assistant reads, as part of the conversation: that can include PLC logic, tag names, comments, I/O
lists and historian data. With `CLAUDE_CODE_USE_BEDROCK=1` these model requests go to Bedrock under your
agreement with AWS, not to Anthropic's API.

**Where in AWS it is processed** depends on the inference profile:

- A geographic profile (`us.`, `eu.`, `apac.` and so on): "Amazon Bedrock automatically selects a commercial
  AWS Region within that geography to process your inference request" ([Route model inference requests across AWS
  Regions with cross-Region inference][aws-cris]).
- A `global.` profile: "your requests can be processed by compute across supported commercial AWS Regions
  worldwide" ([Global cross-Region inference][aws-global]).

**What AWS says it does with it.** Rungstone cannot see or change any of this; these are AWS's own statements,
and your agreement with AWS is what applies:

- Model providers: "Model providers don't have any access to those accounts", meaning the accounts Bedrock
  runs the models in ([Data protection][aws-dp]). The FAQ says inputs and outputs "are not shared with any
  model providers" ([Amazon Bedrock FAQs][aws-faq]).
- Training: "AWS and the third-party model providers will not use any inputs to or outputs from Amazon
  Bedrock to train" Amazon's or third-party models ([Amazon Bedrock FAQs][aws-faq]).
- Your own logs: "Model invocation logging is disabled by default" ([Monitor model invocation using
  CloudWatch Logs and Amazon S3][aws-log]). If your company turns it on, full requests and responses are
  written to CloudWatch Logs or S3 in your account and kept until you delete them.
- Retention for abuse detection depends on the model. For Claude Fable 5, 5.1 and 5.2 and Opus 5.6 (Claude
  Code's default primary model on Bedrock), "Amazon Bedrock retains all traffic, except from accounts approved
  for zero data retention (ZDR), for up to 30 days" ([Amazon Bedrock abuse detection][aws-abuse]). In the
  default retention mode, "AWS may retain your inputs and outputs for abuse detection" ([Data
  retention][aws-retention]). That page also describes a `none` mode (zero data retention) and says: "For
  Anthropic Claude models, contact your AWS account manager to discuss eligibility."
- Human review: "Classifier-flagged traffic will be subject to potential human review performed by AWS"
  ([Amazon Bedrock abuse detection][aws-abuse]), and flagged traffic processed in the US or under a global
  profile "will be reviewed in the US" ([Automated review and human review in Amazon Bedrock][aws-review]).

**What still goes to Anthropic.** On Bedrock, Claude Code's [Data usage][cc-data] page says:

- Error reporting, telemetry and bug reporting are off by default.
- Session quality surveys are on by default; `CLAUDE_CODE_DISABLE_FEEDBACK_SURVEY=1` turns them off.
- The WebFetch domain check is on by default and reaches Anthropic: "Only the hostname is sent, not the full
  URL, path, or page contents." `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC` does not turn it off; the
  `skipWebFetchPreflight` setting does.

The page does not list everything Claude Code sends when it starts or updates itself; check [Data
usage][cc-data] for the current list.

**What Rungstone promises:** nothing about how AWS or Anthropic handle, keep or use your data. Read the
pages linked here and your own AWS agreement, and check that sending the project to your AWS account is
allowed by your customer contracts, NDAs, site rules and export-control obligations. This setup still sends
the project off your machine: it is not a fit where policy says PLC logic or plant data may not leave the site.

## Codex

OpenAI's Codex documentation has a page on running Codex against Amazon Bedrock, with `amazon-bedrock`
provider settings and OpenAI models hosted in Bedrock ([Use ChatGPT and Codex with Amazon Bedrock][codex-bedrock]),
and AWS documents an OpenAI-compatible API on Bedrock ([Responses API][aws-mantle]). Those pages were
only partly read for this guide, and Rungstone's Codex package has not been run against Bedrock or any other
customer-hosted endpoint. Whether it works there is not established.

## Sources

Read on 2026-12-22.

- [Claude Code on Amazon Bedrock][cc-bedrock] (Claude Code docs)
- [Data usage][cc-data] (Claude Code docs)
- [Data protection][aws-dp] (Amazon Bedrock User Guide)
- [Data retention][aws-retention] (Amazon Bedrock User Guide)
- [Amazon Bedrock abuse detection][aws-abuse] (Amazon Bedrock User Guide)
- [Automated review and human review in Amazon Bedrock][aws-review] (Amazon Bedrock User Guide)
- [Monitor model invocation using CloudWatch Logs and Amazon S3][aws-log] (Amazon Bedrock User Guide)
- [Route model inference requests across AWS Regions with cross-Region inference][aws-cris] (Amazon Bedrock User Guide)
- [Global cross-Region inference][aws-global] (Amazon Bedrock User Guide)
- [Amazon Bedrock FAQs][aws-faq] (AWS)
- [Use ChatGPT and Codex with Amazon Bedrock][codex-bedrock] (OpenAI)
- [Responses API][aws-mantle] (Amazon Bedrock User Guide)

[cc-bedrock]: https://code.claude.com/docs/en/amazon-bedrock
[cc-data]: https://code.claude.com/docs/en/data-usage
[aws-dp]: https://docs.aws.amazon.com/bedrock/latest/userguide/data-protection.html
[aws-retention]: https://docs.aws.amazon.com/bedrock/latest/userguide/data-retention.html
[aws-abuse]: https://docs.aws.amazon.com/bedrock/latest/userguide/abuse-detection.html
[aws-review]: https://docs.aws.amazon.com/bedrock/latest/userguide/automated-review-human-review.html
[aws-log]: https://docs.aws.amazon.com/bedrock/latest/userguide/model-invocation-logging.html
[aws-cris]: https://docs.aws.amazon.com/bedrock/latest/userguide/cross-region-inference.html
[aws-global]: https://docs.aws.amazon.com/bedrock/latest/userguide/global-cross-region-inference.html
[aws-faq]: https://aws.amazon.com/bedrock/faqs/
[codex-bedrock]: https://learn.chatgpt.com/codex/amazon-bedrock
[aws-mantle]: https://docs.aws.amazon.com/bedrock/latest/userguide/bedrock-mantle.html
