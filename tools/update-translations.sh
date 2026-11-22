#!/bin/bash
# Regenerate the gettext template and merge it into every language file.
# New or changed strings are left empty in each .po for a translator (see
# tools/translate-po.py), then compiled with tools/compile-translations.sh.
# Run from anywhere.
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
app="$root/big-video-converter"
locale="$app/locale"
pot="$locale/big-video-converter.pot"

# Locations name the file without its line, relative to the app tree, so an
# edit elsewhere in a file leaves every catalog untouched.
cd "$app"
mapfile -t sources < <(find usr/share -name '*.py' | sort)
xgettext --from-code=UTF-8 --language=Python --keyword=_ --keyword=ngettext:1,2 --keyword=pgettext:1c,2 --keyword=_count_text:1,2 --add-location=file --no-wrap \
	--package-name=big-video-converter --msgid-bugs-address='' \
	--copyright-holder='BigLinux' -o "$pot" "${sources[@]}"
sed -i '/^"POT-Creation-Date:/d' "$pot"

for po in "$locale"/*.po; do
	lang=${po##*/}
	lang=${lang%.po}
	msgmerge --update --no-wrap --add-location=file --backup=none --no-fuzzy-matching "$po" "$pot"
	# msgfmt --check-header warns about placeholder or missing header fields.
	# The revision date is only filled in when absent, so reruns cause no churn.
	sed -i -e '/^"POT-Creation-Date:/d;/^"PO-Revision-Date: YEAR/d' \
		-e 's/FULL NAME <EMAIL@ADDRESS>/BigLinux/;s/LANGUAGE <LL@li.org>/BigLinux/' "$po"
	grep -q '^"PO-Revision-Date:' "$po" ||
		sed -i "0,/^\"Last-Translator:/s//\"PO-Revision-Date: $(date -u +'%Y-%m-%d %H:%M+0000')\\\\n\"\\n&/" "$po"
	printf '%-6s untranslated: %s\n' "$lang" "$(msgattrib --untranslated "$po" | grep -c '^msgid' || true)"
done
