ARG BUILD_FROM
FROM $BUILD_FROM

# Python + git only, keep the image minimal
RUN apk add --no-cache python3 py3-pip git

WORKDIR /app

# Upstream alexandrepa/mcp-cookidoo pinned to an exact, tested commit.
# Upstream's main branch was rewritten in Oct 2026 (v1.0.0: fastmcp 4,
# cookidoo-api 0.19, no requirements.txt) and is NOT compatible with this
# add-on. Change this hash only deliberately, after testing.
ARG MCP_COOKIDOO_REF=6d45166c2a85be25d7cf9998c529972f394ca121
RUN git clone https://github.com/alexandrepa/mcp-cookidoo.git /app/mcp-cookidoo \
    && cd /app/mcp-cookidoo \
    && git checkout ${MCP_COOKIDOO_REF} \
    && rm -rf .git

# Overlay a fixed cookidoo_service.py: upstream logs in with a hardcoded
# locale; this version reads COOKIDOO_COUNTRY / COOKIDOO_LANGUAGE from the
# environment and keeps TLS certificate verification enabled.
COPY cookidoo_service.py /app/mcp-cookidoo/cookidoo_service.py

# Guided-cooking steps (weighable ingredients, preset machine settings)
COPY schemas.py guided.py /app/mcp-cookidoo/

# Install exact, tested dependency versions (upstream's own requirements
# are unpinned and would pull in incompatible major versions).
COPY requirements.lock.txt /app/requirements.lock.txt
RUN pip install --no-cache-dir --break-system-packages \
        -r /app/requirements.lock.txt

# Run as an unprivileged user, not root
RUN addgroup -S mcp && adduser -S mcp -G mcp \
    && chown -R mcp:mcp /app

COPY run_server.py /app/run_server.py
COPY rootfs /

RUN chmod a+x /etc/services.d/cookidoo-mcp/run \
    && chmod a+x /etc/services.d/cookidoo-mcp/finish

EXPOSE 8765
