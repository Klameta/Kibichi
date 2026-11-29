#!/bin/sh
set -eu

: "${DOMAIN:=localhost}"
: "${PUBLIC_PORT:=8080}"
: "${CADDY_TLS_MODE:=off}"
: "${GRAFANA_PROXY_USER:=admin}"
: "${GRAFANA_PROXY_PASSWORD:?GRAFANA_PROXY_PASSWORD must be set}"
: "${GRAFANA_ENABLED:=false}"
: "${DEMO_AUTH_ENABLED:=false}"
: "${PUBLIC_BIND_ADDRESS:=127.0.0.1}"
: "${PUBLIC_BASE_URL:=}"

if ! printf '%s\n' "$DOMAIN" | grep -Eq '^([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)*[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?$'; then
	echo "DOMAIN must be a hostname." >&2
	exit 2
fi
if ! printf '%s\n' "$GRAFANA_PROXY_USER" | grep -Eq '^[A-Za-z0-9._-]{1,64}$'; then
	echo "GRAFANA_PROXY_USER contains unsupported characters." >&2
	exit 2
fi
case "$GRAFANA_ENABLED" in
	true|false) ;;
	*) echo "GRAFANA_ENABLED must be true or false." >&2; exit 2 ;;
esac
case "$DEMO_AUTH_ENABLED" in
	true|false) ;;
	*) echo "DEMO_AUTH_ENABLED must be true or false." >&2; exit 2 ;;
esac
if [ "$DEMO_AUTH_ENABLED" = true ] && [ "$PUBLIC_BIND_ADDRESS" != 127.0.0.1 ]; then
	echo "Demo authentication requires PUBLIC_BIND_ADDRESS=127.0.0.1." >&2
	exit 2
fi
case "$PUBLIC_PORT" in
	''|*[!0-9]*) echo "PUBLIC_PORT must be a numeric TCP port." >&2; exit 2 ;;
esac
if [ "$PUBLIC_PORT" -lt 1 ] || [ "$PUBLIC_PORT" -gt 65535 ]; then
	echo "PUBLIC_PORT must be between 1 and 65535." >&2
	exit 2
fi

case "$CADDY_TLS_MODE" in
	off)
		site_scheme='http://'
		https_headers=''
		ws_scheme=ws
		;;
	internal)
		site_scheme=''
		https_headers='Strict-Transport-Security "max-age=31536000; includeSubDomains"'
		ws_scheme=wss
		;;
	acme)
		if [ "$PUBLIC_PORT" -ne 443 ]; then
			echo "ACME TLS-ALPN requires PUBLIC_PORT=443." >&2
			exit 2
		fi
		site_scheme=''
		https_headers='Strict-Transport-Security "max-age=31536000; includeSubDomains"'
		ws_scheme=wss
		;;
	*)
		echo "CADDY_TLS_MODE must be off, internal, or acme." >&2
		exit 2
		;;
esac

ws_authority="$DOMAIN:$PUBLIC_PORT"
if [ -n "$PUBLIC_BASE_URL" ]; then
	case "$PUBLIC_BASE_URL" in
		http://*) ws_scheme=ws; ws_authority=${PUBLIC_BASE_URL#http://} ;;
		https://*) ws_scheme=wss; ws_authority=${PUBLIC_BASE_URL#https://} ;;
		*) echo "PUBLIC_BASE_URL must use http or https and contain only the public origin." >&2; exit 2 ;;
	esac
	case "$ws_authority" in
		"$DOMAIN") ;;
		"$DOMAIN":*)
			external_port=${ws_authority#"$DOMAIN":}
			case "$external_port" in
				''|*[!0-9]*) echo "PUBLIC_BASE_URL must contain a valid hostname and optional port." >&2; exit 2 ;;
			esac
			if [ "$external_port" -lt 1 ] || [ "$external_port" -gt 65535 ]; then
				echo "PUBLIC_BASE_URL port must be between 1 and 65535." >&2
				exit 2
			fi
			;;
		*) echo "PUBLIC_BASE_URL hostname must match DOMAIN and must not include a path." >&2; exit 2 ;;
	esac
	if { [ "$CADDY_TLS_MODE" = off ] && [ "$ws_scheme" != ws ]; } \
		|| { [ "$CADDY_TLS_MODE" != off ] && [ "$ws_scheme" != wss ]; }; then
		echo "PUBLIC_BASE_URL scheme must match CADDY_TLS_MODE." >&2
		exit 2
	fi
fi
ws_origin="$ws_scheme://$ws_authority"

export GRAFANA_PROXY_PASSWORD_HASH
GRAFANA_PROXY_PASSWORD_HASH="$(caddy hash-password --plaintext "$GRAFANA_PROXY_PASSWORD")"
export GRAFANA_PROXY_PASSWORD_HASH

awk -v scheme="$site_scheme" -v tls_mode="$CADDY_TLS_MODE" -v https_headers="$https_headers" -v ws_origin="$ws_origin" -v grafana_enabled="$GRAFANA_ENABLED" '
	/@@SITE_SCHEME@@/ {
		sub(/@@SITE_SCHEME@@/, scheme)
		print
		next
	}
	/@@HTTPS_HEADERS@@/ {
		if (https_headers != "") print "\t\t" https_headers
		next
	}
	/@@WS_ORIGIN@@/ {
		sub(/@@WS_ORIGIN@@/, ws_origin)
		print
		next
	}
	/@@TLS_DIRECTIVE@@/ {
		if (tls_mode == "internal") {
			print "\ttls {"
			print "\t\tprotocols tls1.3 tls1.3"
			print "\t\tissuer internal"
			print "\t}"
		} else if (tls_mode == "acme") {
			print "\ttls {"
			print "\t\tprotocols tls1.3 tls1.3"
			print "\t\tissuer acme {"
			print "\t\t\tdisable_http_challenge"
			print "\t\t}"
			print "\t}"
		}
		next
	}
	/@@GRAFANA_ROUTE@@/ {
		print "\t@grafana path /grafana /grafana/*"
		print "\thandle @grafana {"
		if (grafana_enabled == "true") {
			print "\t\tbasic_auth {"
			print "\t\t\t{$GRAFANA_PROXY_USER} {$GRAFANA_PROXY_PASSWORD_HASH}"
			print "\t\t}"
			print "\t\treverse_proxy grafana:3000"
		} else {
			print "\t\trespond 404"
		}
		print "\t}"
		next
	}
	{ print }
' /etc/caddy/Caddyfile.template > /tmp/Caddyfile

caddy validate --config /tmp/Caddyfile --adapter caddyfile
exec caddy run --config /tmp/Caddyfile --adapter caddyfile
