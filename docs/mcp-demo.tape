# Records docs/mcp-demo.gif: Claude Code answering questions through the MCP server.
# Run from the repo root with the server registered:  vhs docs/mcp-demo.tape
Output docs/mcp-demo.gif
Set Shell "bash"
Set FontSize 15
Set Width 1200
Set Height 760
Set Padding 20
Set TypingSpeed 35ms
Set Theme "Dracula"

Hide
Type "export PS1='$ ' && clear" Enter
Show

Type `claude -p "Which Texas counties are Push tier? Top 3, one short line each. Plain text, no markdown." --allowedTools mcp__starlink-market-model` Enter
Wait+Line@90s /^\$$/
Sleep 6s
Type "clear" Enter

Type `claude -p "Okanogan County, WA has high need. Why is it only Low priority? Two sentences. Plain text, no markdown." --allowedTools mcp__starlink-market-model` Enter
Wait+Line@90s /^\$$/
Sleep 6s
Type "clear" Enter

Type `claude -p "Where does Baltimore, MD rank? Plain text, no markdown, three sentences at most." --allowedTools mcp__starlink-market-model` Enter
Wait+Line@90s /^\$$/
Sleep 6s
