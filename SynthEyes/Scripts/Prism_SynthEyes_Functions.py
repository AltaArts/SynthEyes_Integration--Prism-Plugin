# -*- coding: utf-8 -*-
#
####################################################
#
# PRISM - Pipeline for animation and VFX projects
#
# www.prism-pipeline.com
#
# contact: contact@prism-pipeline.com
#
####################################################
#
#
# Copyright (C) 2016-2023 Richard Frangenberg
# Copyright (C) 2023 Prism Software GmbH
#
# Licensed under GNU LGPL-3.0-or-later
#
# This file is part of Prism.
#
# Prism is free software: you can redistribute it and/or modify
# it under the terms of the GNU Lesser General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# Prism is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Lesser General Public License for more details.
#
# You should have received a copy of the GNU Lesser General Public License
# along with Prism.  If not, see <https://www.gnu.org/licenses/>.
###########################################################################
###########################################################################
#
#                    SynthEyes Integration for Prism2
#
#       https://github.com/AltaArts/SynthEyes_Integration--Prism-Plugin
#
#
#                           Joshua Breckeen
#                              Alta Arts
#                          josh@alta-arts.com
#
###########################################################################


import os
import sys
import platform
import logging
import time
import ctypes
from ctypes import wintypes
import json
import zlib
import base64
import tempfile
import re
from contextlib import contextmanager
from typing import TYPE_CHECKING


PLUGINROOT = os.path.dirname(os.path.dirname(__file__))
PYTHONLIBS = os.path.join(PLUGINROOT, "PythonLibs", "Python313")

sys.path.append(PYTHONLIBS)
import mss


from qtpy.QtCore import *
from qtpy.QtGui import *
from qtpy.QtWidgets import *

if eval(os.getenv("PRISM_DEBUG", "False")):
    try:
        del sys.modules["widget_import_scenedata"]
    except:
        pass

from PrismUtils.Decorators import err_catcher as err_catcher


from Prism_SynthEyes_Listener import PrismCommsListener

from Synth_Formats import (SynthFormatNames,
                           SynthExrCompress,
                           SynthMovCodecs,
                           SynthMP4Codecs,
                           SynthMP4Qual,
                           SynthSubSample,
                           SynthInterp)


logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from PrismCore import PrismCore
    from ProjectBrowser import ProjectBrowser
    from PrismSettings import UserSettings
    from StateManager import StateManager


#   Constants for the Prism State Notes System
STATE_NOTE_STEP = 10
STATE_NOTE_SIZE_LIMIT = 512


#   Helpers to Convert Python Bool to SynthEyes 0/1
def boolToBit(boolInp: bool) -> int:
    return int(boolInp)
def bitToBool(boolInt: int) -> bool:
    return (boolInt == 1)


class Prism_SynthEyes_Functions(object):
    def __init__(self, core:"PrismCore", plugin):
        self.core = core
        self.plugin = plugin

        self.mediaChooser = None

        self.synthEyes = None
        self.synthPath:str = None
        self.initSyPy3()
        self.loadSettings()

        #   Socket Comms Bridge Thread
        self.Listener = PrismCommsListener(self, host="127.0.0.1", port=self.commsPort)
        self.Listener.bridge.commandReceived.connect(self.handleIncomingCommand)
        self.Listener.start()

        ##  CALLBACKS
        self.core.registerCallback("postInitialize", self.setupPrismMenu, plugin=self.plugin)
        self.core.registerCallback("onStateManagerOpen", self.onStateManagerOpen, plugin=self.plugin, priority=20)
        self.core.registerCallback("onStateManagerShow", self.onStateManagerShow, plugin=self.plugin, priority=20)
        self.core.registerCallback("onProjectBrowserStartup", self.onProjectBrowserStartup, plugin=self.plugin)
        self.core.registerCallback("onUserSettingsOpen", self.onUserSettingsOpen, plugin=self.plugin)
        self.core.registerCallback("onUserSettingsSave", self.onUserSettingsSave, plugin=self.plugin,)
        self.core.registerCallback("prePublish", self.prePublish, plugin=self.plugin)
        self.core.registerCallback("postPublish", self.postPublish, plugin=self.plugin)


    @err_catcher(name=__name__)
    def startup(self, origin:"PrismCore"):
        if platform.system() == "Linux":
            origin.timer.stop()

            if "prism_project" in os.environ and os.path.exists(os.environ["prism_project"]):
                curPrj = os.environ["prism_project"]

            else:
                curPrj = self.core.getConfig("globals", "current project")

            if curPrj != "":
                self.core.changeProject(curPrj)
            return False

        styleSheet = self.core.setActiveStyleSheet("SynthEyes")

        qapp = QApplication.instance()

        if qapp:
            for w in qapp.topLevelWidgets():
                w.setStyleSheet(styleSheet["css"])
                w.update()

        appIcon = QIcon(os.path.join(self.core.prismRoot, "Scripts", "UserInterfacesPrism", "p_tray.png"))
        qapp.setWindowIcon(appIcon)

        origin.timer.stop()
        origin.startAutosaveTimer()


    #   Load from Prism User Settings    
    @err_catcher(name=__name__)
    def loadSettings(self):
        self.synthSettings = self.core.getConfig("SynthEyes")

        if not self.synthSettings:
            logger.debug("SynthEyes settings not found.")
            self.synthSettings = self.createDefaultSettings()

        self.commsPort = int(self.synthSettings["commsPort"])

        #   Write Port to Temp File for Menu Script to Read
        portFile = os.path.join(tempfile.gettempdir(), "prism_synth_port.txt")
        with open(portFile, "w") as f:
            f.write(str(self.commsPort))

        logger.debug("Loaded SynthEyes Settings")


    #   Get Defaults from Variables and Save to User Settings (Prism.json)    
    @err_catcher(name=__name__)
    def createDefaultSettings(self):
        sData = {}
        #   Get Defaults from Variables
        sData["SynthEyes"] = self.synthDefaults

        #   Save to User Settings
        self.core.setConfig(data=sData)

        logger.debug("Created new SynthEyes settings.")
        return self.synthDefaults


    ##########################################################
    ##    TO BE ABLE TO CONNECT FROM SEPARATE PROCESSES     ##
    ## vvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvv ##
    # import random
    # import string

    # # Generate a Random port (49152 - 65535)
    # def getRandomPort(self):
    #     port = random.randint(49152, 65535)
    #     return port

    # # Generate a Random 12-character Alphanumeric String
    # def getRandomPin(self):
    #     chars = string.ascii_letters + string.digits
    #     pin = ''.join(random.choices(chars, k=12))
    #     return pin
    ## ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^ ##
    ##########################################################



    ###########################################
    ##         PRISM SYNTHEYES BRIDGE        ##
    ###########################################

    #   Parses the Integration Path and Imports SyPy3
    @err_catcher(name=__name__)
    def initSyPy3(self):
        if self.synthEyes:
            return self.synthEyes

        try:
            integrations = self.core.integration.getIntegrations()
            synthData = integrations.get("SynthEyes")

            if not synthData:
                logger.warning("ERROR: SynthEyes integration not found")

            self.synthPath = synthData[0]

            if not self.synthPath or not os.path.exists(self.synthPath):
                logger.warning(f"ERROR: Invalid SynthEyes path: {self.synthPath}")

            if self.synthPath not in sys.path:
                sys.path.append(self.synthPath)

            import SyPy3

            self.synthEyes = SyPy3.SyLevel()

            ##########################################################
            ##    TO BE ABLE TO CONNECT FROM SEPARATE PROCESSES     ##
            ## vvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvvv ##
            # self.synth_port = self.getRandomPort()
            # self.synth_pin = self.getRandomPin()
            # self.synthEyes.OpenExisting(self.synth_port, self.synth_pin)
            ## ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^ ##
            ##########################################################

            self.synthEyes.OpenExisting()

            logger.debug("Imported SynthEyes SyPy3")
            return self.synthEyes

        except Exception:
            logger.exception("initSyPy3 failed")


    #   Queries Script Menu Items and Finds Prism Script ID's.
    #   Creates Custom Prism Menu in SynthEyes Main Toolbar.
    @err_catcher(name=__name__)
    def setupPrismMenu(self):
        #   Ensure Menus Exist
        self.synthEyes.InitMenu()

        #   Find SynthEyes Prism Script Menu
        mainMenu = self.synthEyes.MainMenu()
        scriptMenu = mainMenu.SubMenuByName("Script")
        prismScriptMenu = scriptMenu.SubMenuByName("Prism")

        if not prismScriptMenu:
            logger.warning("ERROR: Prism script menu not found")
            self.core.popup("ERROR:\n\n"
                            "Prism is unable to start.\n"
                            "The Prism Script menu cannot be found in\n"
                            "the SynthEyes script directory.\n"
                            "Try restarting Prism.")
            return
        
        #   Find SynthEyes Menu Action Numbers for Prism Scripts
        for item in range(prismScriptMenu.Count()):
            actID = prismScriptMenu.IDByPos(item)
            actName = prismScriptMenu.NameByPos(item)

            #   Add SynthEyes Action ID's to Data Dict
            for entry in self.synthMenuData:
                if actName == entry["scriptName"]:
                    entry["actionID"] = actID
                    break

        #   Validate Discovered Prism Menu Items
        missing = [e["scriptName"] for e in self.synthMenuData if e["actionID"] is None]
        if missing:
            logger.warning(f"ERROR: Missing script actions: {missing}")

        #   Build Custom Prism Menu (skip if already exists)
        prismMenu = mainMenu.SubMenuByName("Prism")

        if not prismMenu.Exists():
            prismMenu = mainMenu.AddSubMenu(9, "Prism")

            for entry in sorted(self.synthMenuData, key=lambda x: x["menuPos"]):
                prismMenu.AddMenuItem(
                    entry["menuPos"],
                    entry["menuName"],
                    entry["actionID"]
                )

            #   Forces a Refresh of the SynthEyes Window to Display the Prism Menu
            hwnd = self.getSynthEyesWindow()
            if hwnd:
                self.forceWindowRedraw(hwnd)

        logger.debug("Prism Menu Setup Complete")


    #   Receives Signal from Listener Thread
    @err_catcher(name=__name__)
    def handleIncomingCommand(self, msg:str):
        command = msg.get("command")

        match command:
            case "saveVersion":
                self.saveVersion()

            case "saveComment":
                self.saveComment()

            case "open_ProjectBrowser":
                self.open_ProjectBrowser()

            case "open_StateManager":
                self.open_StateManager()

            case "open_PrismSettings":
                self.open_PrismSettings()


    ###################################################
    ##       Called From SynthEyes Prism Tools       ##   
    ###################################################

    @err_catcher(name=__name__)
    def saveVersion(self):
        self.core.saveScene()

    @err_catcher(name=__name__)
    def saveComment(self):
        self.core.saveWithComment()

    @err_catcher(name=__name__)
    def open_ProjectBrowser(self):
        self.core.projectBrowser()

    @err_catcher(name=__name__)
    def open_StateManager(self):
        self.core.stateManager()

    @err_catcher(name=__name__)
    def open_PrismSettings(self):
        self.core.prismSettings()


    #######################################
    ##             Helpers               ##   
    #######################################

    #   Finds the Open SynthEyes Window on the Screen
    @err_catcher(name=__name__)
    def getSynthEyesWindow(self) -> int | None:
        #   Get Windows user32 DLL Functions
        user32 = ctypes.windll.user32
        EnumWindows = user32.EnumWindows
        EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
        GetWindowText = user32.GetWindowTextW
        GetWindowTextLength = user32.GetWindowTextLengthW
        IsWindowVisible = user32.IsWindowVisible

        #   Build the Expected Window Title Prefix "<scene_name> - SynthEyes"
        sceneName = self.getCurrentFileName(path=False)
        sceneName = os.path.splitext(sceneName)[0]
        winPrefix = f"{sceneName} - SynthEyes"

        target_hwnd = None

        #   Called for Each Top-level Window
        def foreach_window(hwnd, lParam):
            nonlocal target_hwnd
            try:
                #   Only Consider Visible Windows
                if IsWindowVisible(hwnd):
                    length = GetWindowTextLength(hwnd)
                    if length > 0:
                        #   Allocate Buffer and Read Window Title
                        buff = ctypes.create_unicode_buffer(length + 1)
                        GetWindowText(hwnd, buff, length + 1)
                        title = buff.value

                        #   Check if Title Matches Expected Name
                        if title.startswith(winPrefix):
                            target_hwnd = hwnd
                            return False
                        
            except Exception:
                pass

            return True

        #   Iterate Through All Top-Level Windows
        EnumWindows(EnumWindowsProc(foreach_window), 0)

        return target_hwnd
    

    #   Attempts to Redraw SynthEyes Window via Focus Switch
    @err_catcher(name=__name__)
    def forceWindowRedraw(self, hwnd:int) -> None:
        user32 = ctypes.windll.user32

        #   Attempt to Find Another Window (fallback to Desktop)
        def get_fallback_hwnd(exclude_hwnd):
            #   Get the Desktop Window
            desktop_hwnd = user32.GetDesktopWindow()
            
            target = None

            EnumWindows = user32.EnumWindows
            EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
            IsWindowVisible = user32.IsWindowVisible
            IsWindow = user32.IsWindow

            def foreach_window(h, lParam):
                nonlocal target
                if IsWindow(h) and IsWindowVisible(h) and h != exclude_hwnd:
                    target = h
                    return False  # stop enumeration once we find a window
                return True

            EnumWindows(EnumWindowsProc(foreach_window), 0)

            return target if target else desktop_hwnd

        #   Get Fallback HWND (Other Window or Desktop)
        fallback_hwnd = get_fallback_hwnd(hwnd)

        #   Switch Focus and then Back to SynthEyes
        user32.SetForegroundWindow(fallback_hwnd)
        ctypes.windll.kernel32.Sleep(50)
        user32.SetForegroundWindow(hwnd)


    #   Makes Mesh Name Using Supplied Context
    @err_catcher(name=__name__)
    def buildMeshName(self, fileName:str, data:dict=None) -> str:
        if isinstance(data, dict):
            name = None

            for key in ("asset", "product", "task"):
                value = data.get(key)
                if value:
                    name = value
                    break

            version = data.get("version")

            if name and version:
                return f"{name}_{version}"
            elif name:
                return name
            elif version:
                return f"{fileName}_{version}"

        return fileName
    

    #   Finds and Changes the Version Suffix (_v001, _v002, _master)
    @err_catcher(name=__name__)
    def updateNameVersion(self, currentName:str, newVerStr:str) -> str | None:
        verPadding = self.core.versionPadding

        pattern = rf"(_v\d{{{verPadding}}}|_master)"
        matches = list(re.finditer(pattern, currentName))

        if matches and newVerStr:
            last_match = matches[-1]
            start, end = last_match.span()

            newName = (
                currentName[:start]
                + f"_{newVerStr}"
                + currentName[end:]
            )

            return newName

        else:
            return None


    #   Increments the Sequence Padding Number
    @err_catcher(name=__name__)
    def incrementFilename(self, basePath:str, pattern:re.Pattern) -> str | None:
        match = pattern.search(basePath)
        if not match:
            logger.warning(f"ERROR: No frame number found in filename: {basePath}")
            return None
        
        numberStr = match.group(1)
        padding = len(numberStr)
        number = int(numberStr) + 1
        new_numberStr = str(number).zfill(padding)

        start, end = match.span(1)
        return basePath[:start] + new_numberStr + basePath[end:]


    #   Search for Beauty Texture Files in Import File Dir
    @err_catcher(name=__name__)
    def findTextureFile(self, filename:str) -> str:
        baseDir = os.path.dirname(filename)
        searchDirs = [baseDir]

        #   Subdir Names to Search
        targetDirs = {
            "textures", "texture", "tex", "maps", "map", "images", "image",
            "surfacing", "shaders", "lookdev", "materials", "mat"
        }

        #   Build Dir Search List
        try:
            for entry in os.listdir(baseDir):
                fullPath = os.path.join(baseDir, entry)

                if not os.path.isdir(fullPath):
                    continue

                if entry.lower() in targetDirs:
                    searchDirs.append(fullPath)

        except Exception:
            pass

        #   Remove Any Duplicates
        searchDirs = list(dict.fromkeys(searchDirs))

        #   Supported Extensions
        exts = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".exr", ".bmp", ".tga"}

        #   Filename Keywords
        colorNames = ["diffuse", "albedo", "basecolor", "base_color", "diff", "dif",
                      "color", "col", "alb", "beauty"]

        #   Search All Files in Dirs
        for d in searchDirs:
            if not os.path.isdir(d):
                continue

            try:
                for root, dirs, files in os.walk(d):
                    depth = os.path.relpath(root, d).count(os.sep)

                    #   Stop at Two Subdir Levels
                    if depth >= 2:
                        dirs[:] = []

                    #   Abort if Not Image
                    for f in files:
                        ext = os.path.splitext(f)[1].lower()
                        if ext not in exts:
                            continue

                        #   Check if Name Matches a Color Name
                        nameLower = f.lower()
                        if any(k in nameLower for k in colorNames):
                            return os.path.join(root, f)

            except Exception:
                continue

        return None


    #   Returns Str of Format Specific Render Settings
    #   (from Synth_Formats.py imports)
    @err_catcher(name=__name__)
    def getRenderOptsStr(self, rSettings:dict) -> str | None:
        format = rSettings["format"]

        if format == ".exr":
            return SynthExrCompress[rSettings["exrCompress"]]
        
        elif format == ".mov":
            return SynthMovCodecs[rSettings["movCodec"]]
        
        elif format == ".mp4":
            return f"{SynthMP4Codecs[rSettings['mp4Codec']]} {SynthMP4Qual[rSettings['mp4Qual']]}"
        
        else:
            return None


    #   Waits for Popup and Returns When it is Valid
    @err_catcher(name=__name__)
    def waitForPopup(self, timeout:float=5.0, poll:float=0.05) -> object | None:
        start = time.time()

        while time.time() - start < timeout:
            popup = self.synthEyes.Popup()

            if popup and popup.IsValid():
                return popup

            time.sleep(poll)

        return None
    
    
    #   Waits for Child Object and Returns When it is Valid
    @err_catcher(name=__name__)
    def waitForChild(self, parent:object, name:str, timeout:float=5.0, poll:float=0.05) -> object | None:
        start = time.time()

        while time.time() - start < timeout:
            try:
                child = parent.ByName(name)
            except Exception:
                child = None

            if child and child.IsValid():
                return child

            time.sleep(poll)

        return None


    #   Waits in QtLoop Until Popup Window is Invalid
    @err_catcher(name=__name__)
    def waitForPopupClose(self, popup:object, timeout:float=600.0) -> None:
        start_time = time.time()
        loop = QEventLoop()

        def finish():
            if loop.isRunning():
                loop.quit()

        def check():
            try:
                if not popup or not popup.IsValid():
                    finish()
                    return

                if time.time() - start_time > timeout:
                    logger.warning("Preview render timed out")
                    finish()
                    return

                QTimer.singleShot(200, check)

            except Exception as e:
                logger.warning(f"Error during popup wait: {e}")
                finish()

        check()

        loop.exec_()



    #######################################
    ##             CALLBACKS             ##
    #######################################

    @err_catcher(name=__name__)
    def onProjectBrowserStartup(self, origin:"ProjectBrowser"):
        origin.setWindowIcon(QIcon(self.prismAppIcon))
        ss = self.core.getActiveStyleSheet()
        origin.setStyleSheet(ss["css"])


    @err_catcher(name=__name__)
    def onUserSettingsOpen(self, origin:"UserSettings"):
        origin.setWindowIcon(QIcon(self.prismAppIcon))
        ss = self.core.getActiveStyleSheet()
        origin.setStyleSheet(ss["css"])


    @err_catcher(name=__name__)
    def onUserSettingsSave(self, origin:"UserSettings"):
        self.loadSettings()


    @err_catcher(name=__name__)
    def onStateManagerOpen(self, origin:"StateManager"):
        origin.setWindowIcon(QIcon(self.prismAppIcon))
        ss = self.core.getActiveStyleSheet()
        origin.setStyleSheet(ss["css"])

        #   Resize StateManager window
        stateManagerWidth = 900
        origin.originalWidth = stateManagerWidth // 2
        origin.resize(stateManagerWidth, 900)

        origin.b_showImportStates.setStyleSheet("padding-left: 1px;padding-right: 1px;")
        origin.b_showExportStates.setStyleSheet("padding-left: 1px;padding-right: 1px;")
        origin.b_createImport.setMinimumWidth(70 * self.core.uiScaleFactor)
        origin.b_createImport.setMaximumWidth(70 * self.core.uiScaleFactor)
        origin.b_createImport.setMinimumHeight(0)
        origin.b_createImport.setMaximumHeight(500 * self.core.uiScaleFactor)
        origin.b_shotCam.setMinimumHeight(0)
        origin.b_shotCam.setMaximumHeight(50 * self.core.uiScaleFactor)
        origin.b_showImportStates.setMinimumWidth(30 * self.core.uiScaleFactor)
        origin.b_showImportStates.setMaximumWidth(30 * self.core.uiScaleFactor)
        origin.b_showExportStates.setMinimumWidth(30 * self.core.uiScaleFactor)
        origin.b_showExportStates.setMaximumWidth(30 * self.core.uiScaleFactor)
        origin.b_createExport.setMinimumWidth(70 * self.core.uiScaleFactor)
        origin.b_createExport.setMaximumWidth(70 * self.core.uiScaleFactor)
        origin.b_createRender.setMinimumWidth(70 * self.core.uiScaleFactor)
        origin.b_createRender.setMaximumWidth(70 * self.core.uiScaleFactor)
        origin.b_createPlayblast.setMinimumWidth(80 * self.core.uiScaleFactor)
        origin.b_createPlayblast.setMaximumWidth(80 * self.core.uiScaleFactor)
        origin.b_description.setMinimumWidth(35 * self.core.uiScaleFactor)
        origin.b_description.setMaximumWidth(35 * self.core.uiScaleFactor)
        origin.b_preview.setMinimumWidth(35 * self.core.uiScaleFactor)
        origin.b_preview.setMaximumWidth(35 * self.core.uiScaleFactor)

        #	Remove Native Buttons
        origin.b_createImport.deleteLater()
        origin.b_createExport.deleteLater()
        origin.b_shotCam.deleteLater()

        #	Create New Scene Button
        origin.b_createShot = QPushButton(origin.w_CreateImports)
        origin.b_createShot.setObjectName("b_createShot")
        origin.b_createShot.setText("New Scene")
        origin.horizontalLayout_3.insertWidget(0, origin.b_createShot)
        origin.b_createShot.clicked.connect(lambda: self.addShot(origin, "scene"))

        #   Add Shot Button
        origin.b_addShot = QPushButton(origin.w_CreateImports)
        origin.b_addShot.setObjectName("b_addShot")
        origin.b_addShot.setText("Add Shot")
        origin.horizontalLayout_3.insertWidget(1, origin.b_addShot)
        origin.b_addShot.clicked.connect(lambda: self.addShot(origin, "shot"))

        #   Add Survey Button
        origin.b_addSurvey = QPushButton(origin.w_CreateImports)
        origin.b_addSurvey.setObjectName("b_addSurvey")
        origin.b_addSurvey.setText("Survey Shot")
        origin.horizontalLayout_3.insertWidget(2, origin.b_addSurvey)
        origin.b_addSurvey.clicked.connect(lambda: self.addShot(origin, "survey"))

        #   Add Mesh Button
        origin.b_addMesh = QPushButton(origin.w_CreateImports)
        origin.b_addMesh.setObjectName("b_addMesh")
        origin.b_addMesh.setText("Mesh")
        origin.horizontalLayout_3.insertWidget(3, origin.b_addMesh)
        origin.b_addMesh.clicked.connect(lambda: origin.createState("ImportMesh"))
        origin.splitter.setSizes([1, 2])

        # Export Scene Button
        origin.b_exportScene = QPushButton(origin.w_CreateExports)
        origin.b_exportScene.setObjectName("b_exportScene")
        origin.b_exportScene.setText("Export Scene")
        origin.b_exportScene.setMaximumSize(QSize(150, 16777215))
        sizePolicy = QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        origin.b_exportScene.setSizePolicy(sizePolicy)
        origin.horizontalLayout_4.insertWidget(0, origin.b_exportScene)
        origin.b_exportScene.clicked.connect(lambda: origin.createState("SceneExport"))

        tip = ("Create New SynthEyes Scene.\n\n"
               "This will start an entirely new scene and import the images(s)\n"
               "This is the same as the 'New' button in the SynthEyes UI.\n\n"
               "Please note this will overwrite any shots in the existing scene.")
        origin.b_createShot.setToolTip(tip)

        tip = ("This will add an additional Shot and Camera to the existing Scene.\n\n"
               "This is the same as the 'Add Shot' button in SynthEyes.")
        origin.b_addShot.setToolTip(tip)

        tip = ("This will add a Survey Shot and Camera to the existing Scene.\n\n"
               "This is the same as the 'Add Survey Shot' button in SynthEyes.")
        origin.b_addSurvey.setToolTip(tip)

        tip = "Import a 3D Mesh object into the Scene."
        origin.b_addMesh.setToolTip(tip)

        tip = "Export the SynthEyes Scene to the desired format."
        origin.b_exportScene.setToolTip(tip)

        tip = ("Create the Desired Render State:\n\n"
               "ImageRender - Same as SynthEyes 'Save Sequence'\n"
               "STMap Render - Same as SynthEyes 'Write Distortion Maps")
        origin.b_createRender.setToolTip(tip)

        tip = ("Creates a Playblast State.\n\n"
               "This uses the SynthEyes 'Preview Movie' from\n"
               "the Perspective View.")
        origin.b_createPlayblast.setToolTip(tip)

        #   Remove Unused States Except for SynthStates
        for state in list(origin.stateTypes.keys()):
            if state not in self.synthStates:
                try:
                    del origin.stateTypes[state]
                except Exception:
                    logger.debug(f"Unable to remove default state: {state}")


    @err_catcher(name=__name__)
    def onStateManagerShow(self, origin:"StateManager"):
        #   Display Import List (Prism closes the list by default)
        origin.gb_import.setChecked(True)


    @err_catcher(name=__name__)
    def prePublish(self, origin:"StateManager"):
        #   DISABLED - DOES NOT INCREASE PERFORMANCE
        # self.publishData = {"orig_prefetchEnabled": self.getPrefetch()}
        # self.setPrefetch(False)

        origin.showMinimized()


    @err_catcher(name=__name__)
    def postPublish(self, origin:"StateManager", pubType, result={}):
        #   DISABLED - DOES NOT INCREASE PERFORMANCE
        # self.setPrefetch(self.publishData["orig_prefetchEnabled"])

        origin.showNormal()



    ###################################################
    ##                  Synth Stuff                  ##
    ###################################################

    #   Context Wrapper for SynthEyes Undo Blocks
    #   Remember: most anytime you set something in Sizzle or SpPy
    #             you need an Undo Block
    @contextmanager
    def UNDO_BLOCK(self, undoName:str):
        '''Context Manager for SynthEyes Undo blocks.\n
           This takes the place of a .Begin()->.Accept()\n
           block.\n\n
           example:\n
               with self.UNDO_BLOCK("Create Mesh"):
                   self.synthEyes.CreateNew("mesh")'''
        
        startedHere = False

        if not self.synthEyes.InUndo():
            self.synthEyes.Begin()
            startedHere = True

        try:
            yield

        except Exception as e:
            logger.warning(f"UNDO FAILED: {undoName} - {e}")

            if startedHere:
                try:
                    self.synthEyes.Cancel()
                except Exception as cancel_err:
                    logger.critical(f"UNDO CANCEL FAILED: {cancel_err}")
            raise

        else:
            if startedHere:
                self.synthEyes.Accept(undoName)


    #   Returns SynthEyes Version
    @err_catcher(name=__name__)
    def getAppVersion(self, origin:"PrismCore") -> str:
        return self.synthEyes.Version()


    #   Returns Bool of Prefetch is Enabled in SynthEyes
    @err_catcher(name=__name__)
    def getPrefetch(self) -> bool:
        try:
            self.synthEyes.InitMenu()
            shotMenu = self.synthEyes.TopMenu("Shot")

            if shotMenu:
                menu_idx = shotMenu.PosByName("Enable Prefetch")
                isChecked_int = shotMenu.IsCheckedByPos(menu_idx)

            logger.debug("Got the Prefetch Enabled State")

            return bitToBool(isChecked_int)
        
        except Exception as e:
            logger.warning(f"ERROR: Unable to get the Prefetch State.: {e}")
            return False
        

    #   Set the SynthEyes Prefetch Enabled/Disabled
    @err_catcher(name=__name__)
    def setPrefetch(self, enable:bool) -> None:
        isEnabled = self.getPrefetch()

        try:
            if enable:
                if not isEnabled:
                    self.synthEyes.PerformActionByNameAndContinue("Enable Prefetch")
            else:
                if isEnabled:
                    self.synthEyes.PerformActionByNameAndContinue("Enable Prefetch")

        except Exception as e:
            logger.warning(f"ERROR: Unable to Set Prefetch State: {e}")


    ##################
    ####  FRAMES  ####

    @err_catcher(name=__name__)
    def getCurrentFrame(self) -> int:
        try:
            currentFrame = self.synthEyes.Frame()
            return currentFrame + 1
        
        except Exception as e:
            logger.warning(f"ERROR: Unable to Get Current Frame from SynthEyes: {e}")
            return None
        

    @err_catcher(name=__name__)
    def setCurrentFrame(self, frame:int) -> None:
        try:
            self.synthEyes.SetFrame(frame - 1)
        
        except Exception as e:
            logger.warning(f"ERROR: Unable to Set Current Frame to SynthEyes: {e}")
            return None


    @err_catcher(name=__name__)
    def getFrameRange(self, origin:"PrismCore", shot:object=None) -> tuple[int, int]:
        try:
            if not shot:
                shot = self.synthEyes.Shots()[0]

            #   SynthEyes internally always starts at 0, and uses a UI offset value for the FrameRange
            start_raw = shot.Get("start")
            end_raw = shot.Get("stop")
            ui_offset = shot.Get("frameUIOffset")

            start_UI = start_raw + ui_offset
            end_UI = end_raw +ui_offset

            return[start_UI, end_UI]
        
        except Exception as e:
            logger.warning(f"ERROR: Unable to Get Framerange from SynthEyes: {e}")
            return [None, None]


    @err_catcher(name=__name__)
    def setFrameRange(self, origin:"PrismCore", startFrame:int, endFrame:int, shot:object=None) -> None:
        try:
            if not shot:
                shot = self.synthEyes.Shots()[0]

            #   SynthEyes internally always starts at 0, and uses a UI offset value for the FrameRange
            ui_offset = shot.Get("frameUIOffset")
            start_raw = startFrame - ui_offset
            end_raw = endFrame - ui_offset

            with self.UNDO_BLOCK("Set Framerange"):
                shot.Set("start", start_raw)
                shot.Set("stop", end_raw)
                self.synthEyes.SetAnimStart(startFrame)
                self.synthEyes.SetAnimEnd(endFrame)
            
            logger.debug("Updated Framerange in SynthEyes")

        except Exception as e:
            logger.warning(f"ERROR: Unable to Set Framerange in SynthEyes: {e}")


    @err_catcher(name=__name__)
    def getShotFrameCount(self, shot:object) -> int:
        try:
            return shot.Get("frameCount")
        
        except Exception as e:
            logger.warning(f"ERROR: Unable to Get Shot's Frame Count: {e}")
            return None
        

    @err_catcher(name=__name__)
    def setShotFrameCount(self, shot:object, frameCount:int) -> bool:
        try:
            result = shot.Set("frameCount", frameCount)
            return result
        
        except Exception as e:
            logger.warning(f"ERROR: Unable to Set Shot's Frame Count: {e}")
            return False


    @err_catcher(name=__name__)
    def getFPS(self, origin) -> float:
        """Get scene framerate.
        
        Args:
            origin: Originating object.
        
        Returns:
            Frames per second.
        """

        try:
            shot = self.synthEyes.Shots()[0]
            fps_full = shot.Get("rate")
            return round(fps_full, 2)
        
        except Exception as e:
            logger.warning(f"ERROR: Unable to Get Scene Framerate: {e}")
            return None


    @err_catcher(name=__name__)
    def setFPS(self, origin, fps:float) -> None:
        """Set scene framerate.
        
        Args:
            origin: Originating object.
            fps: Frames per second to set.
        """

        self.core.popup("Be advised:<br><br>"
                        "SynthEyes does not support setting the<br>"
                        "framerate once a Scene-shot has been set.")

        # try:
        #     shot = self.synthEyes.Shots()[0]

        #     with self.UNDO_BLOCK("Set Framerate"):
        #         shot.Set("rate", float(fps))
        
        # except Exception as e:
        #     logger.warning(f"ERROR: Unable to Set Scene Framerate: {e}")


    @err_catcher(name=__name__)
    def getResolution(self) -> list[int]:
        """Get render resolution.
        
        Returns:
            List of [width, height] in pixels.
        """

        try:
            shot = self.synthEyes.Shots()[0]
            width = shot.Get("width")
            height = shot.Get("height")
            return [int(width), int(height)]

        except Exception as e:
            logger.warning(f"ERROR: Unable to Get Scene Resolution: {e}")
            return [None, None]


    @err_catcher(name=__name__)
    def setResolution(self, width:int = None, height:int = None) -> None:
        """Set render resolution.
        
        Args:
            width: Width in pixels. Defaults to None (unchanged).
            height: Height in pixels. Defaults to None (unchanged).
        """

        self.core.popup("Be advised:<br><br>"
                        "SynthEyes does not support setting the<br>"
                        "resolution once a Scene-shot has been set.")
        # try:
        #     shot = self.synthEyes.Shots()[0]

        #     with self.UNDO_BLOCK("Set Resolution"):
        #         if width is not None:
        #             shot.Set("width", width)
        #         if height is not None:
        #             shot.Set("height", height)

        # except Exception as e:
        #     logger.warning(f"ERROR: Unable to Set Scene Resolution: {e}")



    ###################
    ####  OBJECTS  ####

    @err_catcher(name=__name__)
    def getObjsByType(self, objType:str) -> list[object]:   
        try:
            match objType:
                case "shot":
                    objs = self.synthEyes.Shots()
                case "object":
                    objs = self.synthEyes.Objects()
                case "camera":
                    objs = self.synthEyes.Cameras()
                case "mesh":
                    objs = self.synthEyes.Meshes()
                case "light":
                    objs = self.synthEyes.Lights()
                case "extra":
                    objs = self.synthEyes.Extras()

            return objs

        except Exception as e:
            logger.warning(f"ERROR: Unable to get list of {objType}")
            return None


    @err_catcher(name=__name__)
    def getObjByUUID(self, objType:str, uuid:str) -> object:
        try:
            objs = self.getObjsByType(objType)

            for obj in objs:
                if obj.UniqID() == uuid:
                    return obj

        except Exception as e:
            logger.warning(f"ERROR: Unable to get {objType} - {uuid}")
            return None
        

    @err_catcher(name=__name__)
    def getObjByName(self, objType:str, objName:str) -> object:
        try:
            objs = self.getObjsByType(objType)

            for obj in objs:
                if obj.Name() == objName:
                    return obj

        except Exception as e:
            logger.warning(f"ERROR: Unable to get {objType} - {objName}")
            return None


    @err_catcher(name=__name__)
    def deleteObjByUUID(self, objType:str, uuid:str) -> bool:
        try:
            objs = self.getObjsByType(objType)

            for obj in objs:
                if obj.UniqID() == uuid:
                    self.synthEyes.Delete(obj)
                    break

            return True

        except Exception as e:
            logger.warning(f"ERROR: Unable to delete {objType} - {uuid}\n{e}")
            return False
    

    @err_catcher(name=__name__)
    def getObjName(self, origin, obj:object) -> str:
        return obj.Name()


    @err_catcher(name=__name__)
    def setObjName(self, synthObj:object, objName:str) -> bool:
        try:
            synthObj.SetName(objName)
            return True

        except Exception as e:
            logger.warning(f"ERROR:  Unable to set Synth Object's Name: {e}")
            return False


    @err_catcher(name=__name__)
    def getObjExported(self, synthObj:object) -> bool:
        try:
            exportInt = synthObj.Get("isExported")
            return bitToBool(exportInt)

        except Exception as e:
            logger.warning(f"ERROR:  Unable to Get Synth Object's Exportable State: {e}")
            return False
        

    @err_catcher(name=__name__)
    def setObjExported(self, synthObj:object, export:bool) -> None:
        try:
            synthObj.Set("isExported", boolToBit(export))

        except Exception as e:
            logger.warning(f"ERROR:  Unable to Set Synth Object's Exportable State: {e}")
            

    ###################
    ####  CAMERAS  ####

    @err_catcher(name=__name__)
    def getCamNodes(self, origin=None, cur:bool=False) -> list[object]:
        return self.synthEyes.Cameras()
    

    @err_catcher(name=__name__)
    def getCamName(self, origin, camera:object) -> str:
        return camera.Name()
    
    
    @err_catcher(name=__name__)
    def getCamFromName(self, camName:str) -> object:
        cameras = self.getCamNodes()
        for cam in cameras:
            if cam.Name() == camName:
                return cam
            
        return None
    

    @err_catcher(name=__name__)
    def getCamFromShot(self, shot:object) -> object:
        try:
            return shot.Get("cam")
        
        except Exception as e:
            logger.warning(f"ERROR: Unable to get Camera from Hot: {e}")
            return None
            

    @err_catcher(name=__name__)
    def getCamFromShotUUID(self, shotUUID:str) -> object:
        shot = self.getObjByUUID("shot", shotUUID)
        if shot:
            return shot.cam
        
        return None


    #################
    ####  SHOTS  ####

    @err_catcher(name=__name__)
    def getShotFromCamera(self, shotObj:object) -> object:
        try:
            return shotObj.cam
        
        except Exception as e:
            logger.warning(f"ERROR: Unable to Get Camera from Shot: {e}")
            return None
    

    @err_catcher(name=__name__)
    def getShotFromCamName(self, camName:str) -> object:
        camera = self.getCamFromName(camName)
        if camera:
            return camera.shot
        
        return None
    

    @err_catcher(name=__name__)
    def getShotHasDistort(self, camName:str) -> bool:
        try:
            camera = self.getCamFromName(camName)

            return bool(camera.Get("lensHasDistortion"))
    
        except Exception as e:
            logger.warning(f"ERROR: Unable to Resolve if Lens has Distortion: {e}")
            return False
    

    @err_catcher(name=__name__)
    def getShotHasLensWorkflow(self, camName:str) -> bool:
        try:
            shot = self.getShotFromCamName(camName)
            lensWorkflow_raw = shot.Get("lensflowState")

            if not lensWorkflow_raw:
                return False

            lensWorkflow_json = lensWorkflow_raw.replace("JSON:", "", 1)
            lensWorkflow_data = json.loads(lensWorkflow_json)
            workflow_num = lensWorkflow_data["workflow"]

            return True if int(workflow_num) > 0 else False

        except Exception as e:
            logger.warning(f"ERROR: Unable to Resolve Lens Workflow: {e}")
            return False


    @err_catcher(name=__name__)
    def getShotPreProcessor(self, shotObj:object) -> object:
        try:
            return shotObj.live
        
        except Exception as e:
            logger.warning(f"ERROR: Unable to Get Shot's Image Preprocessor: {e}")
            return None
        

    @err_catcher(name=__name__)
    def changeShotImages(self, shot:object, newPath:str, frameCount:int) -> bool:
        try:
            #   Change Image Path Name
            shot.Set("nm", newPath)

        except Exception as e:
            logger.warning(f"ERROR: Unable to Change Short Images: {e}")
            return False

        #   Update Frame Count
        self.setShotFrameCount(shot, frameCount)
        
        #   Flush Old Image Cache
        shot.Call("Flush")

        return True
        

    @err_catcher(name=__name__)
    def getOutputRez(self, shot:object) -> float:
        try:
            pProc = self.getShotPreProcessor(shot)
            if not pProc:
                return 1.0
            
            return pProc.Get("subsample")
        
        except Exception as e:
            logger.warning(f"ERROR: Unable to Get Shot's Image Sampling: {e}")
            return 1.0
        

    @err_catcher(name=__name__)
    def setOutputRez(self, shot:object, scaleStr:str=None, scaleCode:float=None) -> None:
        try:
            pProc = self.getShotPreProcessor(shot)
            if not pProc:
                return

            #   Get SynthEyes Settings Code
            if scaleStr:
                scaleCode = SynthSubSample[scaleStr]

            #   Set Subsample Value        
            pProc.Set("subsample", scaleCode)

        except Exception as e:
            logger.warning(f"ERROR: Unable to Set Shot's Image Sampling: {e}")
            return
        

    @err_catcher(name=__name__)
    def getOutputSampleFilter(self, shot:object) -> float:
        try:
            pProc = self.getShotPreProcessor(shot)
            if not pProc:
                return 0.0
            
            return pProc.Get("interpolation")
        
        except Exception as e:
            logger.warning(f"ERROR: Unable to Get Shot's Sampling Filter: {e}")
            return 0.0
        

    @err_catcher(name=__name__)
    def setOutputSampleFilter(self, shot:object, filterStr:str=None, filterCode:float=None) -> None:
        pProc = self.getShotPreProcessor(shot)
        if not pProc:
            logger.warning("ERROR: Unable to Get Shot's Image Preprocessor.")
            return
        
        try:
            #   Get SynthEyes Settings Code
            if filterStr:
                filterCode = SynthInterp[filterStr]

            #   Set Subsample Filter
            pProc.Set("interpolation", filterCode)
            
        except Exception as e:
            logger.warning(f"ERROR: Unable to Set Shot's Sampling Filter: {e}")
            return



    ###################################################
    ##                 File Handling                 ##   
    ###################################################

    #   Returns Current SynthEyes File Name/Path
    @err_catcher(name=__name__)
    def getCurrentFileName(self, origin=None, path=True):
        currentFileName = self.synthEyes.SNIFileName()

        if not path:
            currentFileName = os.path.basename(currentFileName)

        return currentFileName
    

    @err_catcher(name=__name__)
    def getSceneExtension(self, origin):
        return self.sceneFormats[0]


    @err_catcher(name=__name__)
    def openScene(self, origin, filepath, force=False):
        if not filepath.endswith(".sni"):
            return False
        
        filepath = os.path.normpath(filepath)

        try:
            self.synthEyes.OpenSNI(filepath)
            logger.debug(f"Opened Scene: {filepath}")
            return True
        
        except Exception as e:
            logger.warning(f"ERROR:  Unable to open Scenefile: {filepath}\n{e}")
            return False
            

    #   Saves .SNI to New Passed Filepath
    @err_catcher(name=__name__)
    def saveScene(self, origin=None, filepath=None, details={}):
        try:
            if filepath:
                filepath = os.path.normpath(filepath)

                #   Set Filename to Scene
                self.synthEyes.SetSNIFileName(filepath)

            #   Find Save Menu Object
            self.synthEyes.InitMenu()
            fileMenu = self.synthEyes.TopMenu("File")
            menu_idx = fileMenu.PosByName("Save")
            menu_id = fileMenu.IDByPos(menu_idx)

            #   Execute Save Action
            self.synthEyes.PerformActionByIDAndContinue(menu_id)

            return True
        
        except Exception as e:
            logger.warning(f"ERROR: Unable to Save the .sni: {e}")
            return False


    @err_catcher(name=__name__)
    def copySceneFile(self, core:"PrismCore", origFile, targetFile, mode=None):             #   TODO - IS THIS EVER USED??

        self.core.popup(f"copy\n\n"
                        f"core: {core}"
                        f"origFile: {origFile}"
                        f"targetFile: {targetFile}"
                        f"mode: {mode}")
        

    #   Finds Open SynthEyes Window and Captures Screenshot
    @err_catcher(name=__name__)
    def captureViewportThumbnail(self) -> QPixmap | None:
        try:
            user32 = ctypes.windll.user32
            IsWindow = user32.IsWindow
            GetWindowRect = user32.GetWindowRect

            #   Get the SynthEyes Window
            target_hwnd = self.getSynthEyesWindow()

            if not target_hwnd or not IsWindow(target_hwnd):
                logger.warning("ERROR: Thumbnail generation failed: Could not find valid SynthEyes window")
                return None

            #   Get Window Rect
            try:
                rect = wintypes.RECT()
                if not GetWindowRect(target_hwnd, ctypes.byref(rect)):
                    logger.warning("ERROR: Thumbnail generation failed: GetWindowRect Failed")
                    return None

                left, top = rect.left, rect.top
                width = rect.right - rect.left
                height = rect.bottom - rect.top

                #   Avoid Zero-width or Zero-height Windows
                if width <= 0 or height <= 0:
                    logger.warning("ERROR: Thumbnail generation failed: Window size invalid")
                    return None

            except Exception as e:
                logger.warning(f"ERROR: Thumbnail generation failed: Error getting window rect: {e}")
                return None

            #   Capture with mss
            with mss.mss() as sct:
                monitor = {"left": left, "top": top, "width": width, "height": height}
                sct_img = sct.grab(monitor)

                #   Convert BGRA to RGB
                rgb_bytes = sct_img.rgb
                stride = sct_img.width * 3

                if len(rgb_bytes) < stride * sct_img.height:
                    logger.warning("ERROR: Thumbnail generation failed: Image buffer smaller than expected")
                    return None

                img = QImage(rgb_bytes, sct_img.width, sct_img.height, stride, QImage.Format_RGB888).copy()
                pixmap = QPixmap.fromImage(img)

            return pixmap

        except Exception as e:
            logger.warning(f"ERROR: Unable to Capture Thumbnail: {e}")
            return None



    #######################################
    ##               SHOTS               ##   
    #######################################
   
    #   Called from StateManager Button
    @err_catcher(name=__name__)
    def addShot(self, origin:"StateManager", mode:str) -> bool | None:
        if mode == "scene":
            question = ("Would you like to Create a New SynthEyes Scene?\n\n"
                        "This will Create a New Clean Scene and Import the Shot.")

        elif mode == "shot":
            question = ("Would you like to Add an Additional Shot (Camera) to the\n"
                        "existing Scene?")
            
        elif mode == "survey":
            question = ("Would you like to Add a Survey Shot (Camera) to the\n"
                        "existing Scene?")
            
        else:
            return False
            
        title = "Create/Add Shot"

        result = self.core.popupQuestion(text=question, title=title)

        if result != "Yes":
            return False

        #   Call to Create the State Creation with Given Mode
        self.addShot_mode = mode
        origin.createState("AddShot")


    #   Called from AddShot State Execute
    @err_catcher(name=__name__)
    def sm_addShot(self, origin, mode:str, shotFilepath:str, details:dict=None) -> str | bool:
        camPrefix = None

        #   Creates New Scene
        if mode == "scene":
            try:
                curr_SniName = self.synthEyes.SNIFileName()
                shot = self.synthEyes.NewSceneAndShot(shotFilepath, asp = 0.0)
                self.synthEyes.SetSNIFileName(curr_SniName)
                camPrefix = self.synthSettings.get("sceneCamPrefix", None)

            except Exception as e:
                logger.warning(f"ERROR: Unable to Create Scene Shot: {e}")
                return False
            
        #   Adds Additional Shot to Current Scene
        elif mode == "shot":
            try:
                shot = self.synthEyes.AddShot(shotFilepath, asp = 0.0)
                camPrefix = self.synthSettings.get("shotCamPrefix", None)

            except Exception as e:
                logger.warning(f"ERROR: Unable to Add Shot: {e}")
                return False

        #   Adds Survey Shot to Current Scene
        elif mode == "survey":
            try:
                shot = self.synthEyes.AddSurveyShot(shotFilepath)
                camPrefix = self.synthSettings.get("surveyCamPrefix", None)

            except Exception as e:
                logger.warning(f"ERROR: Unable to Add Survey Shot: {e}")
                return False

        if details and camPrefix:
            #   Renames Camera
            try:
                camName = f"{camPrefix}{details['identifier']}_{details['version']}"
            
                for obj in shot.Objects():
                    if obj.Name().lower().startswith("camera"):
                        with self.UNDO_BLOCK("Rename Camera"):
                            self.setObjName(obj, camName)
                        break

            except Exception as e:
                logger.warning(f"ERROR: Unable to Rename Shot: {e}")

        self.synthEyes.Redraw()

        try:
            #   Find Edit Shot Menu Object
            self.synthEyes.InitMenu()
            shotMenu = self.synthEyes.TopMenu("Shot")
            menu_idx = shotMenu.PosByName("Edit Shot")
            menu_id = shotMenu.IDByPos(menu_idx)

            #   Execute Edit Shot Action
            self.synthEyes.PerformActionByIDAndContinue(menu_id)

        except Exception as e:
            logger.warning(f"ERROR: Unable to Call 'Edit Shot' Menu: {e}")

        return shot.UniqID()
    

    #   Called From AddShot State when Changing Version
    @err_catcher(name=__name__)
    def sm_changeShotImages(self, origin, shot:object, newPath:str, verStr:str, frameCount:int) -> str:
        #   Change Images in SynthEyes
        with self.UNDO_BLOCK("Change Shot Images"):
            result = self.changeShotImages(shot, newPath, frameCount)

        if result:
            #   Attempts to Rename Camera with New Version
            try:
                camera = self.getCamFromShot(shot)
                camName_curr = self.getCamName(self, camera)

                camName_new = self.updateNameVersion(camName_curr, verStr)
                if camName_new:
                    with self.UNDO_BLOCK("Rename Camera"):                    
                        self.setObjName(camera, camName_new)

            except Exception as e:
                logger.warning(f"Unable to Update Camera Version Name: {e}")
            
        self.synthEyes.Validate(shot)

        return result



    #######################################
    ##           IMPORT MESH             ##   
    #######################################

    #   Called from ImportMesh State Execute
    @err_catcher(name=__name__)
    def sm_import_importToApp(self, origin, doImport:bool, update:bool, impFileName:str, data:dict=None) -> dict:
        fileName = os.path.splitext(os.path.basename(impFileName))
        ext = fileName[1].lower()

        if ext not in self.importFormats:
            self.core.popup(f"Format {ext} is not supported for SynthEyes Mesh Import.")
            return {"result": False, "doImport": doImport}
        
        filePath = os.path.normpath(impFileName)

        #   Get Existing Mesh
        meshObj = self.getObjByUUID("mesh", data["meshUUID"])

        ##   Update Existing Mesh
        if update and meshObj:
            #   Capture Original Mesh Data
            meshName_curr = self.getObjName(self, meshObj)
            meshTrans_orig = meshObj.trans

            with self.UNDO_BLOCK("Update Mesh"):
                #   Load Mesh from New Filepath
                meshObj.Call("ReadMesh", filePath)
                #   Apply Original Transforms
                meshObj.Set("trans", meshTrans_orig)

            #   Change Mesh Name
            meshName_new = self.updateNameVersion(meshName_curr, data['version'])
            if meshName_new:
                with self.UNDO_BLOCK("Rename Mesh"):
                    self.setObjName(meshObj, meshName_new)

            #   Find 'Beauty' Texture File and Set in SynthEyes if Exists
            texFile = self.findTextureFile(filePath)
            if texFile:
                with self.UNDO_BLOCK("Load Texture"):
                    meshObj.Set("txFilename", texFile)
                    result = meshObj.Call("txReadTextureFromFile")

            result = meshObj.UniqID()
            doImport = True

        ##   Create New Mesh
        else:
            #   Create Mesh Name
            meshName = self.buildMeshName(fileName[0], data)

            with self.UNDO_BLOCK("Import Mesh"):
                #   Create New Mesh from Filepath
                scn = self.synthEyes.Scene()
                meshObj = scn.Call("ReadMesh", filePath)

            if not meshObj:
                return {"result": False, "doImport": False}

            with self.UNDO_BLOCK("Rename Mesh"):
                #   Set Mesh Name
                self.setObjName(meshObj, meshName)

            #   Find 'Beauty' Texture File and Set in SynthEyes if Exists
            texFile = self.findTextureFile(filePath)
            if texFile:
                with self.UNDO_BLOCK("Load Texture"):
                    meshObj.Set("txFilename", texFile)
                    result = meshObj.Call("txReadTextureFromFile")

            result = meshObj.UniqID()
            doImport = True

        return {"result": result, "doImport": doImport}
        

    @err_catcher(name=__name__)
    def sm_import_preDelete(self, origin, delData:dict):
        try:
            uuid = delData["meshUUID"]

            with self.UNDO_BLOCK("Delete Mesh"):
                self.deleteObjByUUID("mesh", uuid)

        except Exception as e:
            logger.warning(e)
        


    #######################################
    ##               EXPORT              ##   
    #######################################

    #   Sanity Check Before State Execution
    @err_catcher(name=__name__)
    def sm_sceneExport_preExecute(self, origin, startFrame:int, endFrame:int) -> list:
        warnings = []

        cameras = self.getCamNodes()

        for camera in cameras:
            camName = camera.Name()
            shot = self.getShotFromCamName(camName)

            #   Check if Shot has been Down-sampled in SynthEyes
            if self.getOutputRez(shot) > 1:
                msg = (f"CAMERA   '{camName}' appears to be down-sampled in the Image Preprocessor.")
                warnings.append([msg, "", 2])

            #   Check if Shot Camera was Solved with Distortion
            hasDistort = self.getShotHasDistort(camName)

            #   Check if Shot Camera has had Lens Workflow Completed
            hasLensWorkflow = self.getShotHasLensWorkflow(camName)

            if hasDistort and not hasLensWorkflow:
                msg = (f"CAMERA   '{camName}':\n"
                    "                appears to have solved distortion,\n"
                    "                and the Lens Workflow script has not\n"
                    "                been completed.")
                warnings.append([msg, "", 2])

        return warnings
    

    @err_catcher(name=__name__)
    def sm_pre_sceneExport(self, origin:"StateManager", rSettings:dict) -> dict:
        #   Get All Shots in Scene
        shots = self.synthEyes.Shots()
       
        orig_camData = []

        ##   Capture Original Framerange for Each Shot
        for shot in shots:
            camObj = self.getCamFromShot(shot)
            camName = self.getCamName(self, camObj)
            orig_start, orig_end = self.getFrameRange(origin, shot)

            fData = {
                "camName": camName,
                "orig_start": orig_start,
                "orig_end": orig_end,
                "orig_play_start": self.synthEyes.AnimStart(),
                "orig_play_end": self.synthEyes.AnimEnd(),
                "orig_currFrame": self.getCurrentFrame()
            }

            orig_camData.append(fData)

            #   Update Frame Range for Each Shot
            with self.UNDO_BLOCK("Set Framerange"):
                self.setFrameRange(origin, rSettings["startFrame"], rSettings["endFrame"], shot)

        rSettings["orig_frameData"] = orig_camData

        ##  Handle Custom Export Overrides
        if rSettings["customExport"]:
            exportData = rSettings["exportData"]

            ##   Capture Original Settings and Set Overrides for Each Camera
            camData = []

            #   Build Lookup for Cameras
            cam_lookup = {
                m["cameraName"]: m["exported"]
                for m in exportData.get("cameraExports", [])
                }

            for cam in self.getCamNodes():
                camName = self.getObjName(self, cam)

                #   Store Original Exported State
                orig_exported = self.getObjExported(cam)

                camData.append({
                    "cameraName": camName,
                    "isExported": orig_exported
                })

                #   Apply Export Override (if present)
                if camName in cam_lookup:
                    with self.UNDO_BLOCK("Set Camera Export State"):
                        self.setObjExported(cam, cam_lookup[camName])

            rSettings["orig_camData"] = camData

            ##   Capture Original Settings and Set Overrides for Each Mesh
            meshData = []

            #   Build Lookup for Meshes
            mesh_lookup = {
                m["meshName"]: m["exported"]
                for m in exportData.get("meshExports", [])
                }

            for mesh in self.synthEyes.Meshes():
                meshName = self.getObjName(self, mesh)

                #   Store Original Exported State
                orig_exported = self.getObjExported(mesh)

                meshData.append({
                    "meshName": meshName,
                    "isExported": orig_exported
                })

                #   Apply Export Override (if present)
                if meshName in mesh_lookup:
                    with self.UNDO_BLOCK("Set Mesh Export State"):
                        self.setObjExported(mesh, mesh_lookup[meshName])

            rSettings["orig_meshData"] = meshData

        #   Create Exporter Settings Data File
        result = self.createExportDataFile(rSettings["exportSettings"])

        #   Run Export Settings Sizzle Script
        if result:
            sPath = os.path.join(self.synthPath, "scripts", "Prism", "PrismUtils", "Prism_Exporter_Setup.szl")
            self.synthEyes.RunScriptFile(sPath)

        return rSettings


    #   Create Export Settings Data File (psuedo Sizzle)
    @err_catcher(name=__name__)
    def createExportDataFile(self, eData:dict) -> bool:
        try:
            #   Header Block
            header = '''//  This file is part of the Prism Integration into SynthEyes.
//
//  This data file is written by the Prism Python script,
//  and is Included in the Prism_Exporter_Setup.szl.  The Sizzle
//  will use these values and set the Exporter settings.

'''

            #   Build Export Settings Block
            settings_lines = []
            for key, value in eData["exporter_Settings"]:
                #   Handle Str vs Ints/Floats
                if isinstance(value, str):
                    val_str = f'"{value}"'
                else:
                    val_str = str(value)

                settings_lines.append(f'    ["{key}", {val_str}]')

            settings_block = "exporter_Settings = [\n"
            settings_block += ",\n".join(settings_lines)
            settings_block += "\n]\n\n"

            #   Build Type Variables Block
            exporter_type = f'exporter_Type = "{eData["exporter_Type"]}"\n'
            exporter_settings_name = f'exporter_SettingsName = "{eData["exporter_SettingsName"]}"\n'

            #   Combine Blocks
            final_text = (
                header +
                settings_block +
                exporter_type +
                exporter_settings_name
            )

            #   Write to Data File
            dataFile = os.path.join(self.synthPath, "scripts", "Prism", "PrismUtils", "PrismExportData.txt")
            with open(dataFile, "w", encoding="utf-8") as f:
                f.write(final_text)

            return True

        except Exception as e:
            logger.warning(f"ERROR: Unable to Create Settings Data File: {e}")
            return False


    #   Called From SceneExport State Execute
    @err_catcher(name=__name__)
    def sm_sceneExport(self, origin, outputType:str, outputName:str, details:dict=None) -> str | bool:
        try:
            synthFormatType = SynthFormatNames[outputType]["synthName"]
            exportPath = os.path.normpath(outputName)

            self.synthEyes.Export(synthFormatType, exportPath)

            result = True

        except:
            return False

        if result:
            return outputName


    @err_catcher(name=__name__)
    def sm_post_sceneExport(self, origin:"StateManager", rSettings:dict) -> None:
        ##   Restore Framerange for Each Shot
        for camData in rSettings.get("orig_frameData", []):
            shot = self.getShotFromCamName(camData["camName"])
            if not shot:
                continue

            with self.UNDO_BLOCK("Restore Framerange"):
                self.setFrameRange(origin, camData["orig_start"], camData["orig_end"], shot)
                self.synthEyes.SetAnimStart(camData["orig_play_start"])
                self.synthEyes.SetAnimEnd(camData["orig_play_end"])
                self.setCurrentFrame(camData["orig_currFrame"])

            #   Reload Cache
            self.synthEyes.Validate(shot)

        ##  Restore Camera and Mesh Export States
        if rSettings.get("customExport"):
            #   Restore Camera Export States
            for camData in rSettings.get("orig_camData", []):
                cam = self.getCamFromName(camData["cameraName"])
                if not cam:
                    continue

                with self.UNDO_BLOCK("Restore Camera Export State"):
                    self.setObjExported(cam, camData["isExported"])

            #   Restore Mesh Export States
            for mData in rSettings.get("orig_meshData", []):
                mesh = self.getObjByName("mesh", mData["meshName"])
                if not mesh:
                    continue

                with self.UNDO_BLOCK("Restore Mesh Export State"):
                    self.setObjExported(mesh, mData["isExported"])


    @err_catcher(name=__name__)
    def sm_export_preDelete(self, origin):
        pass



    #######################################
    ##          IMAGE RENDER             ##   
    #######################################

    #   Sanity Check Before State Execution
    @err_catcher(name=__name__)
    def sm_render_preExecute(self, origin, rData:dict) -> list:
        warnings = []

        camName = rData["currentCam"]
        shot = self.getShotFromCamName(camName)

        #   Check if Shot has been Down-sampled in SynthEyes
        if self.getOutputRez(shot) > 1:
            msg = (f"CAMERA   '{camName}' appears to be down-sampled in the Image Preprocessor.")
            warnings.append([msg, "", 2])

        #   Check if Shot Camera was Solved with Distortion
        hasDistort = self.getShotHasDistort(camName)

        #   Check if Shot Camera has had Lens Workflow Completed
        hasLensWorkflow = self.getShotHasLensWorkflow(camName)

        if hasDistort and not hasLensWorkflow:
            msg = (f"CAMERA   '{camName}':\n"
                   "             appears to have solved distortion,\n"
                   "             and the Lens Workflow script has not\n"
                   "             been completed.")
            warnings.append([msg, "", 2])

        return warnings
    

    #   Called Before Render to Capture Current Settings
    @err_catcher(name=__name__)
    def sm_render_preRender(self, origin:"StateManager", rSettings) -> dict:
        shot = self.getShotFromCamName(rSettings["currentCam"])

        #   Capture Original Settings
        orig_start, orig_end = self.getFrameRange(origin, shot)
        rSettings["orig_start"] = orig_start
        rSettings["orig_end"] = orig_end
        rSettings["orig_currFrame"] = self.getCurrentFrame()
        rSettings["orig_renderScale"] = self.getOutputRez(shot)
        rSettings["orig_renderFilter"] = self.getOutputSampleFilter(shot)

        #   Update Frame Range
        with self.UNDO_BLOCK("Set Framerange"):
            self.setFrameRange(origin, rSettings["startFrame"], rSettings["endFrame"], shot)

        #   Sets Output Scaling and Scale Filter
        if rSettings["scaleOverride"]:
            with self.UNDO_BLOCK("Scale Image"):
                self.setOutputRez(shot, scaleStr=rSettings["renderScale"])
                self.setOutputSampleFilter(shot, filterStr=rSettings["renderFilter"])

        return rSettings
    

    #   Renders with SynthEyes 'Save Sequence'
    @err_catcher(name=__name__)
    def sm_render_Sequence(self, origin, stateManager, outputPath:str, rSettings:dict) -> str | bool:
        #   Get Format Specific Render Settings
        optStr = self.getRenderOptsStr(rSettings)

        #   Make Render Include String
        settingsStr = ("imp: "
                       f"{boolToBit(rSettings['include_RGB'])},"
                       f"{boolToBit(rSettings['include_Alpha'])},"
                       f"{boolToBit(rSettings['include_Mesh'])},"
                       "<>"
                    #    f"{boolToBit(rSettings['include_Burnin'])}"            #   TODO - Look at Burn-in
                      )

        try:
            shot = self.getShotFromCamName(rSettings["currentCam"])

            #   Configure SynthEyes Render Settings
            with self.UNDO_BLOCK("Set RenderSettings"):
                shot.Set("renderFile", outputPath)
                shot.Set("renderCompression", optStr)
                shot.Set("renderSettings", settingsStr)

            #   Run Render
            with self.UNDO_BLOCK("Render"):
                result = shot.Call("Render")

        except Exception as e:
            logger.warning(f"ERROR: Unable to Render Image Sequence: {e}")
            return False

        #   Return Bool of SynthEyes Int Result
        return bitToBool(result)


    @err_catcher(name=__name__)
    def sm_render_postRender(self, origin:"StateManager", rSettings:dict):
        shot = self.getShotFromCamName(rSettings["currentCam"])

        #   Restore Frame Range
        with self.UNDO_BLOCK("Restore Framerange"):
            self.setFrameRange(origin, rSettings["orig_start"], rSettings["orig_end"], shot)
            self.setCurrentFrame(rSettings["orig_currFrame"])

        #   Restore Render Scale
        with self.UNDO_BLOCK("Restore Image Scale"):
            self.setOutputRez(shot, scaleCode=rSettings["orig_renderScale"])
            self.setOutputSampleFilter(shot, filterCode=rSettings["orig_renderFilter"])
        
        self.synthEyes.Validate(shot)



    #######################################
    ##           STMAP RENDER            ##   
    #######################################

    #   Sanity Check Before State Execution
    @err_catcher(name=__name__)
    def sm_render_stMap_preSubmit(self, origin, rData:dict) -> list:
        warnings = []

        camName = rData["currentCam"]
        shot = self.getShotFromCamName(camName)

        #   Check if Shot has been Down-sampled in SynthEyes
        if self.getOutputRez(shot) > 1:
            msg = (f"CAMERA   '{camName}' appears to be down-sampled in the Image Preprocessor.\n\n"
                   "           NOTE: At present it seems SynthEyes does not scale the 'Re-Distort' STMap")
            warnings.append([msg, "", 2])

        #   Check if Shot has been Down-sampled in SynthEyes
        if rData["scaleOverride"] and rData["renderScale"] != "100%":
            msg = (f"CAMERA   '{camName}' has 'Output Scale Override' enabled.\n\n"
                   "          NOTE: At present it seems SynthEyes does not scale the 'Re-Distort' STMap")
            warnings.append([msg, "", 2])

        #   Check if Shot Camera was Solved with Distortion
        hasDistort = self.getShotHasDistort(camName)

        #   Check if Shot Camera has had Lens Workflow Completed
        hasLensWorkflow = self.getShotHasLensWorkflow(camName)

        if hasDistort and not hasLensWorkflow:
            msg = (f"CAMERA   '{camName}':\n"
                   "             appears to have solved distortion,\n"
                   "             and the Lens Workflow script has not\n"
                   "             been completed.")
            warnings.append([msg, "", 2])

        return warnings


    #   Called Before Render to Capture Current and Set Custom Settings
    @err_catcher(name=__name__)
    def sm_render_preRender_stMap(self, origin, cameraName:str, rData:dict) -> dict:
        ##  Capture Current Settings
        shot = self.getShotFromCamName(cameraName)
        rData["orig_renderScale"] = self.getOutputRez(shot)
        rData["orig_renderFilter"] = self.getOutputSampleFilter(shot)
        rData["orig_exrUVMcmp"] = self.synthEyes.GetPrefFromVar("exrUVMcmp")
        rData["orig_currFrame"] = self.getCurrentFrame()

        ##  Set Render Settings
        if rData["scaleOverride"]:
            with self.UNDO_BLOCK("Scale Image"):
                self.setOutputRez(shot, scaleStr=rData["renderScale"])
                self.setOutputSampleFilter(shot, filterStr=rData["renderFilter"])

        self.synthEyes.BeginPref()
        self.synthEyes.SetPrefFromVar("exrUVMcmp", rData["exrUVMcmp"])
        self.synthEyes.AcceptPref()

        return rData


    @err_catcher(name=__name__)
    def sm_render_stMap(self,
                        stateManager:"StateManager",
                        stType:str,
                        rangeType:str,
                        outputName:str,
                        rSettings:dict,
                        context:dict=None) -> str | bool:
        
        #########################################################################################
        # .WriteRedistortImage(filenm, clip)
        # .WriteRedistortSequence(fnm, cmp, flt, walp, clip)
        # .WriteUndistortImage(filenm, clip)
        # .WriteUndistortSequence(fnm, cmp, flt, walp, clip)

        #  Writes a sequence of UVMaps, starting at the given first filename (must include any leading zeros).
        #  Cmp is the compression specification string;
        #  flt=1 for a full floating-point map or =0 for 16bit;
        #  walp is 2 to write premultiplied alpha, 1 for non-premultiplied, or 0 for no alpha;
        #  clp=1 to clip to 0..1, or =0 to allow out-of-range color values (safety areas).
        #########################################################################################

        shot = self.getShotFromCamName(rSettings["currentCam"])

        #   STMap Sequence
        if rangeType == "sequence":
            result = self.saveDistortSeq(stateManager, shot, outputName, rSettings, mode=stType)

        #   STMap Single Image
        else:
            if stType == "redistort":
                stFunct = "WriteRedistortImage"

            elif stType == "undistort":
                stFunct = "WriteUndistortImage"

            with self.UNDO_BLOCK("Render StMap Image(s)"):
                resultInt = shot.Call(stFunct, outputName)
                if bitToBool(resultInt):
                    result = "Success"
                else:
                    result = "Error"

        return result
    

    @err_catcher(name=__name__)
    def saveDistortSeq(self,
                       stateManager:"StateManager",
                       shot:object,
                       filePath:str,
                       rSettings:dict,
                       mode:str="redistort") -> str:
        
        result = "Success"

        #   RE Pattern for Sequence Padding
        pattern = re.compile(r"(\d+)(?=\.[^.]+$)")

        frame_start = rSettings["startFrame"]
        frame_end = rSettings["endFrame"]

        #   Create Progress UI
        typeName = mode.capitalize()
        progText = f"     Rendering STMap {typeName} sequence...     "
        progress = ProgressUI(progText, frame_start, frame_end, title="STMap Render Progress")

        currentPath = filePath

        try:
            #   Use Sizzle STMap Single Render in Loop of Frames
            with self.UNDO_BLOCK("Dist Sequence"):
                for frame in range(frame_start, frame_end + 1):
                    if progress.checkCanceled():
                        logger.warning("Render Canceled by User.")
                        result = "Canceled"
                        break

                    self.setCurrentFrame(frame)

                    if mode == "redistort":
                        success = bitToBool(shot.Call("WriteRedistortImage", currentPath))
                    else:
                        success = bitToBool(shot.Call("WriteUndistortImage", currentPath))

                    if not success:
                        result = "Error"

                    progress.update(frame)

                    newPath = self.incrementFilename(currentPath, pattern)
                    if not newPath:
                        result = "Error"
                        break
                    currentPath = newPath

            progress.close()

        except Exception as e:
            logger.warning(f"Failed to render STMap sequence: {e}")
            result = "Error"

        return result


    #   Called after Render to Restore Original Settings
    @err_catcher(name=__name__)
    def sm_render_postRender_stMap(self, origin:"StateManager", cameraName:str, rData:dict):
        #   Restore Scaling
        shot = self.getShotFromCamName(cameraName)
        with self.UNDO_BLOCK("Restore Image Scale"):
            self.setOutputRez(shot, scaleCode=rData["orig_renderScale"])
            self.setOutputSampleFilter(shot, filterCode=rData["orig_renderFilter"])

        #   Restore EXR Compression
        self.synthEyes.BeginPref()
        self.synthEyes.SetPrefFromVar("exrUVMcmp", rData["orig_exrUVMcmp"])
        self.synthEyes.AcceptPref()

        #   Restore Framerange
        with self.UNDO_BLOCK("Restore Framerange"):
            self.setCurrentFrame(rData["orig_currFrame"])



    #######################################
    ##             PLAYBLAST             ##   
    #######################################

    @err_catcher(name=__name__)
    def sm_playblast_preExecute(self, origin, rData:dict) -> list:
        warnings = []

        camName = rData["currentCam"]
        shot = self.getShotFromCamName(camName)

        #   Check if Shot has been Down-sampled in SynthEyes
        if self.getOutputRez(shot) > 1:
            msg = (f"CAMERA   '{camName}' appears to be down-sampled in the Image Preprocessor.")
            warnings.append([msg, "", 2])

        #   Check if Shot Camera was Solved with Distortion
        hasDistort = self.getShotHasDistort(camName)

        #   Check if Shot Camera has had Lens Workflow Completed
        hasLensWorkflow = self.getShotHasLensWorkflow(camName)

        if hasDistort and not hasLensWorkflow:
            msg = (f"CAMERA   '{camName}':\n"
                   "             appears to have solved distortion,\n"
                   "             and the Lens Workflow script has not\n"
                   "             been completed.")
            warnings.append([msg, "", 2])

        return warnings
    

        #   Called Before Render to Capture Current Settings
    @err_catcher(name=__name__)
    def sm_playblast_preRender(self, origin, rSettings:dict) -> dict:
        shot = self.getShotFromCamName(rSettings["currentCam"])
        camera = self.getCamFromName(rSettings["currentCam"])

        #   Capture Original Settings
        orig_start, orig_end = self.getFrameRange(origin, shot)
        rSettings["orig_start"] = orig_start
        rSettings["orig_end"] = orig_end
        rSettings["orig_currFrame"] = self.getCurrentFrame()
        rSettings["orig_renderScale"] = self.getOutputRez(shot)
        rSettings["orig_renderFilter"] = self.getOutputSampleFilter(shot)

        #   Update Frame Range
        with self.UNDO_BLOCK("Set Framerange"):
            self.setFrameRange(origin, rSettings["startFrame"], rSettings["endFrame"], shot)

        #   Sets Output Scaling and Scale Filter
        if rSettings["scaleOverride"]:
            with self.UNDO_BLOCK("Scale Image"):
                self.setOutputRez(shot, scaleStr=rSettings["renderScale"])
                self.setOutputSampleFilter(shot, filterStr=rSettings["renderFilter"])

        #   Capture Current View
        self.synthEyes.InitMenu()
        currView = self.synthEyes.View()

        #   Set View to Perspective (has to be for Preview Movie)
        if currView != "Prespective":
            rSettings["currView"] = currView
            self.synthEyes.SetView("Perspective")

        #   Set Active Shot (Tracker Host)
        with self.UNDO_BLOCK("Set Camera"):
            self.synthEyes.SetActive(camera)

        return rSettings


    @err_catcher(name=__name__)
    def sm_render_playblast(self, origin, stateManager:"StateManager", outputPath:str, rSettings:dict) -> str | bool:
        #   Get Format Specific Render Settings
        optStr = self.getRenderOptsStr(rSettings)

        #   Build Viewport Items Command
        settingsStr = (
            "prvu: "
            "0,"                                            #   Unknown
            f"{boolToBit(rSettings["include_Items"])},"     #   Include Viewport Items
            f"{boolToBit(rSettings["include_Grid"])},"      #   Include Grid
            "1,"                                            #   Square Pixels
            f"{boolToBit(rSettings["include_RGB"])},"       #   Include RGB
            f"{boolToBit(rSettings["include_Depth"])},"     #   Include Depth
            f"{boolToBit(rSettings["include_Alpha"])},"     #   Include Alpha
            f"{boolToBit(rSettings["include_Burnin"])}"     #   No Seeming to Work (unknown format)
        )

        shot = self.getShotFromCamName(rSettings["currentCam"])

        #   Apply Settings to Scene
        with self.UNDO_BLOCK("Playblast Settings"):
            shot.Set("previewFile", outputPath)
            shot.Set("previewSettings", settingsStr)
            shot.Set("previewCompression", optStr)

        try:
            #   Get Perspective View and "Click" Preview Movie Action
            perspVu = self.synthEyes.Main().ByClass("Perspect")
            perspVu.PerformActionByNameAndContinue("Persp/Preview Movie")

            #   Wait for and Capture Popup Window
            popup_preview = self.waitForPopup(timeout=5)

            if not popup_preview:
                logger.warning("ERROR: Preview popup did not appear")
                return False

            #   Wait for and Capture "Start" Button on Popup Window
            start_btn = self.waitForChild(popup_preview, "Start", timeout=5)

            if not start_btn:
                logger.warning("ERROR: Start button not found in popup")
                return False

            #   "Click" the Start Button
            try:
                start_btn.ClickAndWait()

            except Exception as e:
                logger.warning(f"ERROR: Failed to click Start button: {e}")
                return False

            #   Wait for the Render to Finish and Popup Close
            self.waitForPopupClose(popup_preview)

            return True

        except Exception as e:
            logger.warning(f"ERROR: Unable to Render Playblast: {e}")
            return False


    @err_catcher(name=__name__)
    def sm_playblast_postRender(self, origin:"StateManager", rSettings:dict):
        shot = self.getShotFromCamName(rSettings["currentCam"])

        #   Restore Frame Range
        with self.UNDO_BLOCK("Restore Framerange"):
            self.setFrameRange(origin, rSettings["orig_start"], rSettings["orig_end"], shot)
            self.setCurrentFrame(rSettings["orig_currFrame"])

        #   Restore Render Scale
        with self.UNDO_BLOCK("Restore Image Scale"):
            self.setOutputRez(shot, scaleCode=rSettings["orig_renderScale"])
            self.setOutputSampleFilter(shot, filterCode=rSettings["orig_renderFilter"])

        #   Restore View if it Was Not Already Perspective
        if rSettings["currView"] != "Perspective":
            self.synthEyes.SetView(rSettings["currView"])

        self.synthEyes.Validate(shot)



    ###################################################
    ##         State Manager States Handling         ##   
    ###################################################

    #   This uses SynthEyes Note objects to store the State Data.
    #   Notes can only store a finite amount of characters, so
    #   the Data is spread over several Note Objects.
    #   The Index Note contains the listing of all the State Notes,
    #   and each State is split to Notes on the tens (1010, 1020, 1030, etc).
    #   And each state is then split amongst 'sub-notes' in sequence (1010, 1011, 1012)
    #   as needed based on the Size Constant.
    #   To save space, the State data is compressed with Zip.


    #   Returns Default State String
    @err_catcher(name=__name__)
    def getDefaultState(self):
        defaultState = """{
        "states": [
            {
                "statename": "publish",
                "comment": "",
                "description": ""
            }
        ]
    }
    """
        return defaultState
    

    #   Compresses State String Json
    @err_catcher(name=__name__)
    def compressState(self, data:dict) -> str:
        raw = json.dumps(data, separators=(",", ":")).encode()
        return base64.b64encode(zlib.compress(raw)).decode()


    #   Decompresses to Json String
    @err_catcher(name=__name__)
    def decompressState(self, txt:str) -> str:
        return json.loads(zlib.decompress(base64.b64decode(txt)).decode())


    #   Creates Simple Checksum for the State Data
    def stateChecksum(self, data:dict) -> str:
        if not isinstance(data, str):
            data = json.dumps(data, separators=(",", ":"))

        return format(zlib.crc32(data.encode()) & 0xffffffff, "08x")


    #   Returns Note Object by Note Number
    @err_catcher(name=__name__)
    def getNoteByNumber(self, num:int) -> object | None:
        for note in self.synthEyes.Notes():
            if note.number == num:
                return note
        return None


    #   Returns Index Note Object
    @err_catcher(name=__name__)
    def getIndexNote(self) -> object:
        return self.getNoteByNumber(1000)


    #   Creates Index Note Object
    @err_catcher(name=__name__)
    def createIndexNote(self) -> object:
        note = self.synthEyes.CreateNew("NOTE")

        note.number = 1000
        note.shotID = 0
        note.show = 0.0
        note.text = self.compressState({"s": []})

        return note


    #   Creates Note Object to Store State Data    
    @err_catcher(name=__name__)
    def createStateNote(self, number:int) -> object:
        note = self.synthEyes.CreateNew("NOTE")

        note.number = number
        note.shotID = 0
        note.show = 0.0

        return note
    

    #   Called to Save State Data
    @err_catcher(name=__name__)
    def sm_saveStates(self, origin:"StateManager"=None, buf:dict=None):
        with self.UNDO_BLOCK("Save States"):
            data = json.loads(buf)

            #   Get Index Note or Defaults if it Doesn't Exist
            index_note = self.getIndexNote()
            if not index_note:
                index_note = self.createIndexNote()

            try:
                old_index = self.decompressState(index_note.text)
                old_states = old_index.get("s", [])
            except Exception:
                old_states = []

            #   Fast lookup: [base, chunks, checksum]
            old_lookup = {
                s[0]: s for s in old_states
                if isinstance(s, list) and len(s) == 3
            }

            new_index_states = []
            used_notes = set()
            
            #   Process Each Prism State
            for i, state in enumerate(data["states"]):
                #   Create Number on the Tens
                base_number = 1000 + STATE_NOTE_STEP * (i + 1)

                #   Compress the State Data
                compressed = self.compressState(state)
                checksum = self.stateChecksum(compressed)

                old_meta = old_lookup.get(base_number)

                #   SKIP if Unchanged
                if old_meta and old_meta[2] == checksum:
                    new_index_states.append(old_meta)

                    #   Mark Existing Notes as Used So They Don’t Get Deleted
                    old_chunks = old_meta[1]
                    used_notes.update(range(base_number, base_number + old_chunks))

                    continue

                #   Split the Data Based on the Size Constant
                chunks = [
                    compressed[j:j + STATE_NOTE_SIZE_LIMIT]
                    for j in range(0, len(compressed), STATE_NOTE_SIZE_LIMIT)
                ]

                #   Write the State Chunks to 'Sub-Notes' (1011, 1012, etc)
                for offset, chunk in enumerate(chunks):
                    note_number = base_number + offset
                    used_notes.add(note_number)

                    note = self.getNoteByNumber(note_number)
                    if not note:
                        note = self.createStateNote(note_number)

                    note.text = chunk

                #   Store the State Note's Metadata
                new_index_states.append([
                    base_number,
                    len(chunks),
                    checksum
                ])

            #   Delete Unused Notes
            old_note_numbers = set()

            for s in old_states:
                try:
                    base, chunks, _ = s
                except Exception:
                    continue

                old_note_numbers.update(range(base, base + chunks))

            to_delete = old_note_numbers - used_notes

            for number in to_delete:
                note = self.getNoteByNumber(number)
                if note:
                    self.synthEyes.Delete(note)

            #   Write Index Note Data
            index_note.text = self.compressState({"s": new_index_states})


    #   Called to Retrieve State Data
    @err_catcher(name=__name__)
    def sm_readStates(self, origin:"StateManager"=None) -> dict:
        #   Get Index Note or Defaults if it Doesn't Exist
        index_note = self.getIndexNote()
        if not index_note:
            return self.getDefaultState()

        try:
            index = self.decompressState(index_note.text)
            states_meta = index.get("s", [])

            if not states_meta:
                return self.getDefaultState()
            
        except Exception:
            logger.warning("ERROR: Failed to decode index note")
            return self.getDefaultState()

        states = []

        #   Process Each Prism State
        for state_meta in states_meta:
            try:
                base, chunks, expected_checksum = state_meta
            except Exception:
                logger.warning("Invalid state metadata, skipping")
                continue

            missing_chunk = False
            chunks_data = []

            #   Reconstruct State from 'Sub-Notes'
            for i in range(chunks):
                note = self.getNoteByNumber(base + i)

                if not note or not note.text:
                    missing_chunk = True
                    break

                chunks_data.append(note.text)

            if missing_chunk:
                continue

            #   Combine Chunks into State
            combined = "".join(chunks_data)

            if not combined:
                continue

            #   Checksum Validation
            if expected_checksum and self.stateChecksum(combined) != expected_checksum:
                logger.warning("ERROR: Corrupted chunk data - skipping state")
                continue

            #   Decompress Data
            try:
                state = self.decompressState(combined)
                states.append(state)

            except Exception as e:
                logger.warning(f"ERROR decoding state: {e}")

        return json.dumps({"states": states}, indent=4)
    

    #   Deletes All State Notes
    @err_catcher(name=__name__)
    def sm_deleteStates(self, origin:"StateManager"=None):
        with self.UNDO_BLOCK("Delete States"):
            index_note = self.getIndexNote()
            if not index_note:
                index_note = self.createIndexNote()

            try:
                index = self.decompressState(index_note.text)
                states_meta = index.get("s", [])
            except Exception:
                states_meta = []

            for state in states_meta:
                base, chunks, _ = state

                for i in range(chunks):
                    note = self.getNoteByNumber(base + i)
                    if note:
                        self.synthEyes.Delete(note)

            index_note.text = self.compressState({"s": []})



#   Simple Progressbar Popup with Cancel Button for Long Renders
class ProgressUI:
    '''Simple Progressbar Popup with Cancel Button for Long Renders'''

    def __init__(self, label, start, end, title="Progress", yOffset=200):
        self.dialog = QProgressDialog(label, "Cancel", start, end)

        self.dialog.setStyleSheet("""
            QProgressBar {
                border: 1px solid #444;
                border-radius: 4px;
                text-align: center;
            }

            QProgressBar::chunk {
                background-color: #3cb043;
            }
            """)
        
        self.dialog.setWindowModality(Qt.WindowModal)
        self.dialog.setWindowFlags(self.dialog.windowFlags() | Qt.WindowStaysOnTopHint)
        self.dialog.setMinimumDuration(0)
        self.dialog.setValue(start)
        self.dialog.setWindowTitle(title)
        self.dialog.show()
        QApplication.processEvents()

        # Optional vertical offset
        self.dialog.move(self.dialog.x(), self.dialog.y() + yOffset)

        self.canceled = False


    def update(self, value: int) -> None:
        '''Update Progressbar.'''

        self.dialog.setValue(value)
        QApplication.processEvents()


    def checkCanceled(self) -> bool:
        '''Returns True if canceled.'''

        if self.dialog.wasCanceled():
            self.dialog.setLabelText("Cancel requested, finishing current frame...")
            self.dialog.repaint()
            QApplication.processEvents()
            self.canceled = True
            return True
        
        return False


    def close(self):
        '''Close the Progress Popup.'''
        self.dialog.close()