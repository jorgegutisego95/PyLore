"""`python -m pylore` (y punto de entrada del ejecutable empaquetado)."""

import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()  # necesario en el ejecutable de Windows
    from pylore.cli import main

    sys.exit(main())
