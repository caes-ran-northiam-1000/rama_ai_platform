-- Finder app wrapper for Rama Launchpad.
-- Launchpad provides the Start core stack action and live service cards.
on run
	set appPath to POSIX path of (path to me)
	set rootPath to do shell script "/usr/bin/dirname " & quoted form of appPath
	set projectRoot to do shell script "/usr/bin/dirname " & quoted form of rootPath
	set pythonPath to "/opt/anaconda3/bin/python3"
	set appScript to projectRoot & "/tools/rama_launchpad/main.py"
	set logPath to projectRoot & "/runtime/launch_me.log"
	set shellLine to "cd " & quoted form of projectRoot & ¬
		" && export RAMA_ROOT=" & quoted form of projectRoot & ¬
		" && (nohup " & quoted form of pythonPath & " " & quoted form of appScript & ¬
		" >> " & quoted form of logPath & " 2>&1 < /dev/null & )"
	do shell script shellLine
end run
