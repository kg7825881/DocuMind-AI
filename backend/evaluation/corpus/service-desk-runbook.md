# Service desk runbook

Internal instructions for the first level of support.

## Priorities

Priority 1 means that a whole site or production cannot work: respond within 15 minutes, around the clock. Priority 2 means that a team is blocked: respond within two hours. Everything else is priority 3 and is answered by the next working day.

## ERR-4032: storage quota reached

The user's network drive is full. Ask them to empty the recycle bin first. If that is not enough, raise the quota by 20 gigabytes once. Further increases need the approval of the cost centre owner.

## ERR-4033: storage unavailable

The file server does not answer. Check the status page, then restart the service "halden-files" on FS-02. If the error returns within ten minutes, call the infrastructure on-call engineer.

## ERR-5120: licence server unreachable

CAD programs cannot start. The licence server restarts every Sunday at 4:00 and needs about 20 minutes. At any other time, open a priority 2 ticket for the engineering tools team.

## VPN does not connect

Ask whether the clock on the laptop is correct, because a difference of more than five minutes breaks the certificate check. Then renew the certificate in the self-service catalogue. Certificates expire after 180 days.

## Locked accounts

An account is locked after eight wrong passwords and opens again after 30 minutes. Unlock it earlier only after confirming the caller's identity by calling back the number in the directory.

## Escalation

If a priority 1 ticket is not resolved after 60 minutes, inform the head of IT, Marta Lindqvist. After three hours, the crisis team takes over.
