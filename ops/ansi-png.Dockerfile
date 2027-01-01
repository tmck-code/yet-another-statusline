# Image used by `make demo/png-docker` to render demo ANSI text to a PNG with
# ops/ansi_png.py. It is self-contained: ImageMagick with the pango coder,
# python3, and the IosevkaTerm Nerd Font (pinned release), so the result does
# not depend on the host's ImageMagick policy or installed fonts.
FROM debian:trixie-slim

ARG NERD_FONTS_VERSION=v3.5.1
ENV XDG_CACHE_HOME=/tmp/.cache

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      imagemagick libmagickcore-7.q16-10-extra python3 fontconfig \
      libpangocairo-1.0-0 ca-certificates curl xz-utils \
 && mkdir -p /usr/share/fonts/truetype/iosevkaterm \
 && curl -fsSL "https://github.com/ryanoasis/nerd-fonts/releases/download/${NERD_FONTS_VERSION}/IosevkaTerm.tar.xz" \
      | tar -xJ -C /usr/share/fonts/truetype/iosevkaterm --wildcards 'IosevkaTermNerdFontMono-Regular.ttf' 'IosevkaTermNerdFontMono-Bold.ttf' 'IosevkaTermNerdFontMono-Italic.ttf' 'IosevkaTermNerdFontMono-BoldItalic.ttf' \
 && fc-cache -f \
 && fc-list | grep -qi "IosevkaTerm Nerd Font Mono" \
 && for p in /etc/ImageMagick-*/policy.xml; do \
      sed -i 's#<policy domain="path" rights="none" pattern="@\*"/>#<!-- @ allowed for ansi_png -->#' "$p"; \
    done \
 && ! grep -q 'pattern="@\*"' /etc/ImageMagick-*/policy.xml \
 && magick -list format | grep -q PANGO \
 && apt-get purge -y --auto-remove curl xz-utils \
 && rm -rf /var/lib/apt/lists/*
