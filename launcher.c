#define UNICODE
#define _UNICODE
#include <windows.h>
#include <shlobj.h>
#include <shellapi.h>
#include <wchar.h>
#include <stdio.h>
extern const unsigned char payload_start[], payload_end[];
#ifndef BUILD_TAG
#define BUILD_TAG L"1.0.0"
#endif
static void fail(const wchar_t *message){MessageBoxW(NULL,message,L"Offline Pharmacy",MB_ICONERROR|MB_OK);}
static void quotePS(const wchar_t *in,wchar_t *out){while(*in){*out++=*in;if(*in==L'\'')*out++=L'\'';in++;}*out=0;}
int WINAPI wWinMain(HINSTANCE hi,HINSTANCE hp,LPWSTR cmd,int show){
 wchar_t base[MAX_PATH],root[1024],runtime[1200],marker[1300],zip[1200],psroot[2400],pszip[2400],command[6000],python[1400],script[1600],ps[MAX_PATH];
 if(FAILED(SHGetFolderPathW(NULL,CSIDL_LOCAL_APPDATA,NULL,SHGFP_TYPE_CURRENT,base))){fail(L"Cannot locate Local App Data.");return 1;}
 swprintf(root,1024,L"%ls\\OfflinePharmacy",base);CreateDirectoryW(root,NULL);
 swprintf(runtime,1200,L"%ls\\runtime-%ls",root,BUILD_TAG);swprintf(marker,1300,L"%ls\\ready.flag",runtime);
 HANDLE mutex=CreateMutexW(NULL,FALSE,L"Local\\OfflinePharmacyExtraction");if(!mutex||WaitForSingleObject(mutex,120000)!=WAIT_OBJECT_0){fail(L"Another startup is in progress. Please try again.");return 1;}
 if(GetFileAttributesW(marker)==INVALID_FILE_ATTRIBUTES){
  CreateDirectoryW(runtime,NULL);swprintf(zip,1200,L"%ls\\runtime-install.zip",root);
  HANDLE f=CreateFileW(zip,GENERIC_WRITE,0,NULL,CREATE_ALWAYS,FILE_ATTRIBUTE_NORMAL,NULL);DWORD done=0;DWORD size=(DWORD)(payload_end-payload_start);
  if(f==INVALID_HANDLE_VALUE||!WriteFile(f,payload_start,size,&done,NULL)||done!=size){if(f!=INVALID_HANDLE_VALUE)CloseHandle(f);fail(L"Cannot extract application files. Check disk space and folder permissions.");ReleaseMutex(mutex);CloseHandle(mutex);return 1;}CloseHandle(f);
  quotePS(runtime,psroot);quotePS(zip,pszip);GetSystemDirectoryW(ps,MAX_PATH);wcscat(ps,L"\\WindowsPowerShell\\v1.0\\powershell.exe");
  swprintf(command,6000,L"\"%ls\" -NoLogo -NoProfile -NonInteractive -Command \"$ErrorActionPreference='Stop'; Expand-Archive -LiteralPath '%ls' -DestinationPath '%ls' -Force\"",ps,pszip,psroot);
  STARTUPINFOW si={0};si.cb=sizeof(si);PROCESS_INFORMATION pi={0};
  if(!CreateProcessW(ps,command,NULL,NULL,FALSE,CREATE_NO_WINDOW,NULL,NULL,&si,&pi)){fail(L"Windows PowerShell is required for first-run extraction.");ReleaseMutex(mutex);CloseHandle(mutex);return 1;}
  DWORD exitcode=1;WaitForSingleObject(pi.hProcess,INFINITE);GetExitCodeProcess(pi.hProcess,&exitcode);CloseHandle(pi.hProcess);CloseHandle(pi.hThread);DeleteFileW(zip);
  if(exitcode!=0){fail(L"Extraction failed. Check available disk space. Windows 10/11 x64 is required.");ReleaseMutex(mutex);CloseHandle(mutex);return 1;}
  f=CreateFileW(marker,GENERIC_WRITE,0,NULL,CREATE_ALWAYS,FILE_ATTRIBUTE_NORMAL,NULL);if(f!=INVALID_HANDLE_VALUE)CloseHandle(f);
 }
 ReleaseMutex(mutex);CloseHandle(mutex);
 swprintf(python,1400,L"%ls\\python.exe",runtime);swprintf(script,1600,L"\"%ls\" \"%ls\\app.py\"",python,runtime);
 {wchar_t logp[1300];swprintf(logp,1300,L"%ls\\startup.log",root);
  SECURITY_ATTRIBUTES sa;sa.nLength=sizeof(sa);sa.lpSecurityDescriptor=NULL;sa.bInheritHandle=TRUE;
  HANDLE lf=CreateFileW(logp,GENERIC_WRITE,FILE_SHARE_READ|FILE_SHARE_WRITE,&sa,CREATE_ALWAYS,FILE_ATTRIBUTE_NORMAL,NULL);
  HANDLE nul=CreateFileW(L"NUL",GENERIC_READ,FILE_SHARE_READ|FILE_SHARE_WRITE,&sa,OPEN_EXISTING,FILE_ATTRIBUTE_NORMAL,NULL);
  STARTUPINFOW si={0};si.cb=sizeof(si);si.dwFlags=STARTF_USESTDHANDLES;si.hStdInput=nul;si.hStdOutput=lf;si.hStdError=lf;
  PROCESS_INFORMATION pi={0};
  if(!CreateProcessW(python,script,NULL,NULL,TRUE,CREATE_NO_WINDOW,NULL,runtime,&si,&pi)){fail(L"Unable to start the local application (python.exe missing or blocked by antivirus). Delete the folder %LOCALAPPDATA%\\OfflinePharmacy\\runtime-* and try again.");return 1;}
  if(WaitForSingleObject(pi.hProcess,6000)==WAIT_OBJECT_0){
   DWORD code=0;GetExitCodeProcess(pi.hProcess,&code);
   if(code!=0){
    char raw[2400]={0};wchar_t msg[2600]={0};DWORD got=0;
    HANDLE rf=CreateFileW(logp,GENERIC_READ,FILE_SHARE_READ|FILE_SHARE_WRITE,NULL,OPEN_EXISTING,FILE_ATTRIBUTE_NORMAL,NULL);
    if(rf!=INVALID_HANDLE_VALUE){ReadFile(rf,raw,sizeof(raw)-1,&got,NULL);CloseHandle(rf);}
    MultiByteToWideChar(CP_UTF8,0,raw,-1,msg,2599);
    wchar_t full[3200];swprintf(full,3200,L"The application stopped while starting (code %lu).\n\n%ls\n\nLog file: %ls",(unsigned long)code,msg,logp);
    fail(full);CloseHandle(pi.hProcess);CloseHandle(pi.hThread);return 1;
   }
  }
  CloseHandle(pi.hProcess);CloseHandle(pi.hThread);
 }
 return 0;
}
