# Scenario 04: FollowUpResolver 12-utterance batch & TTL

| # | utterance | task_status | browser_alive | age_min | kind | rule | needs_resnapshot |
| ---: | --- | --- | --- | ---: | --- | --- | --- |
| 1 | `play the first video` | `idle` | `True` | 0.0 | `FOLLOWUP` | `fresh_browser_page_verb` | `False` |
| 2 | `click next` | `idle` | `True` | 0.0 | `FOLLOWUP` | `fresh_browser_page_verb` | `False` |
| 3 | `scroll down` | `idle` | `True` | 0.0 | `FOLLOWUP` | `fresh_browser_page_verb` | `False` |
| 4 | `pause video` | `idle` | `True` | 0.0 | `FOLLOWUP` | `fresh_browser_page_verb` | `False` |
| 5 | `open https://example.com` | `idle` | `True` | 0.0 | `NEW` | `explicit_new_url` | `False` |
| 6 | `hi how are you` | `idle` | `True` | 0.0 | `CHAT` | `chat_starter` | `False` |
| 7 | `list files` | `idle` | `True` | 0.0 | `NEW` | `default_new_task` | `False` |
| 8 | `play a gaming video on it` | `waiting_user` | `True` | 0.0 | `ANSWER` | `waiting_user_is_answer` | `False` |
| 9 | `try the second link instead` | `running` | `True` | 0.0 | `STEER` | `running_task_steer` | `False` |
| 10 | `switch to open https://github.com` | `running` | `True` | 0.0 | `NEW` | `explicit_switch` | `False` |
| 11 | `click next` | `idle` | `True` | 31.0 | `FOLLOWUP` | `stale_browser_needs_resnapshot` | `True` |
| 12 | `play a video` | `idle` | `False` | 0.0 | `NEW` | `default_new_task` | `False` |
