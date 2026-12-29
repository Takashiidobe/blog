-- rewrite relative .md links (with optional #fragment) to .html for the built site
function Link(el)
	if not el.target:match("^%a+:") then
		el.target = el.target:gsub("%.md(#.*)$", ".html%1"):gsub("%.md$", ".html")
	end
	return el
end
