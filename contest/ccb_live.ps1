[Console]::OutputEncoding=[System.Text.Encoding]::UTF8
$ErrorActionPreference='Stop'
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes;
$ae=[System.Windows.Automation.AutomationElement]
$scope=[System.Windows.Automation.TreeScope]
function Filter-Element($prop,$val) {New-Object System.Windows.Automation.PropertyCondition($prop,$val)}
$windows=$ae::RootElement.FindAll($scope::Children,(Filter-Element $ae::ClassNameProperty 'Chrome_WidgetWin_1'))
foreach($win in $windows){
$proc=Get-Process -Id $win.Current.ProcessId -ErrorAction SilentlyContinue
if($proc.ProcessName -ne 'msedge' -and $proc.ProcessName -ne 'chrome'){continue}
$doc=$win.FindFirst($scope::Descendants,(Filter-Element $ae::ControlTypeProperty ([System.Windows.Automation.ControlType]::Document)))
if($null -eq $doc){continue}
$up=$null
if(-not $doc.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern,[ref]$up)){continue}
$uri=$up.Current.Value
if($uri -notmatch '^https://ccb\.xctf\.org\.cn/'){continue}

if(([uri]$uri).AbsolutePath -cne '/saas/contest/web/contest/flag/YOUR_CONTEST_ID/ContestPage'){continue}
$txt=[System.Collections.Generic.List[string]]::new()
foreach($e in $doc.FindAll($scope::Descendants,[System.Windows.Automation.Condition]::TrueCondition)){
  if($e.Current.ControlType -ne [System.Windows.Automation.ControlType]::Text){continue}
  $s=$e.Current.Name.Trim()
  if($s -eq "全部公告"){break}
  if($s.Length -gt 0){$txt.Add($s)}
}
if($txt.Contains('场景管理')){
  Write-Output (ConvertTo-Json -Compress -InputObject $txt)
  exit 0
}
}
exit 3
