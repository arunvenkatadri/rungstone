#!/bin/bash
rm -rf /tmp/rslocal/work && mkdir -p /tmp/rslocal/work/.agents/skills && cp -R ${RS:-/tmp/rs-main}/fixtures /tmp/rslocal/work/ && cp -R ${RS:-/tmp/rs-main}/dist/codex/rungstone/skills/* /tmp/rslocal/work/.agents/skills/
rm -rf ${RS:-/tmp/rs-main}/skills/rungstone-plc/.rungstone /tmp/two_tank_* 2>/dev/null
