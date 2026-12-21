#pragma once

#include <string>

namespace LocalWebMonitor {
void Start();
void SetStatus(const char* status);
void SetHeard(const char* text);
void SetReply(const char* text);
std::string StatusJson();
}  // namespace LocalWebMonitor
