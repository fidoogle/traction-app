"""The chat assistant (see PLAN-CHAT.md).

  context.py   who is asking, which teams they can reach, a read-only session
  registry.py  how a tool is declared, validated and run
  tools.py     the tools themselves (read-only; they reuse the web UI's scoping)

Everything here is read-only and limited to the asking user's teams. Nothing in
this package reads People Analyzer data.
"""
