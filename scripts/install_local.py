import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from mdpreview_core.release import install_named_bundle, verify_bundle

if __name__=='__main__':
    source,destination=sys.argv[1:3]
    install_named_bundle(source,destination,verify_bundle,lambda app:None,lambda app:True)
    print('Installed verified application: '+destination)
