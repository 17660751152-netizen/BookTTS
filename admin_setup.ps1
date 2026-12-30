$log = 'D:\BookTTS\logs\admin_setup.log'
"started $(Get-Date -Format o)" | Out-File $log -Encoding utf8
# 1) firewall: allow TCP 8000 on private networks only
Remove-NetFirewallRule -DisplayName 'BookTTS' -ErrorAction SilentlyContinue
New-NetFirewallRule -DisplayName 'BookTTS' -Direction Inbound -Protocol TCP -LocalPort 8000 -Profile Private -Action Allow | Out-Null
'firewall ok' | Out-File $log -Append -Encoding utf8
# 2) power: never sleep / never hibernate on AC, lid-close does nothing on AC
powercfg /change standby-timeout-ac 0
powercfg /change hibernate-timeout-ac 0
powercfg /change disk-timeout-ac 0
powercfg /setacvalueindex SCHEME_CURRENT SUB_BUTTONS LIDACTION 0
powercfg /setactive SCHEME_CURRENT
'power ok' | Out-File $log -Append -Encoding utf8
"done $(Get-Date -Format o)" | Out-File $log -Append -Encoding utf8
