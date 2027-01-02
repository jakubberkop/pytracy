// Path filtering and string helpers.
#pragma once

#include <string>
#include <string_view>
#include <vector>

#ifdef _WIN32
inline constexpr char PATH_SEPARATOR = '\\';
#else
inline constexpr char PATH_SEPARATOR = '/';
#endif

// Makes paths comparable: Windows paths ignore case and accept both slashes.
inline std::string normalize_path(std::string path)
{
#ifdef _WIN32
	for (char& c : path)
	{
		if (c == '/')
		{
			c = '\\';
		}
		else if (c >= 'A' && c <= 'Z')
		{
			c = static_cast<char>(c - 'A' + 'a');
		}
	}
#endif
	return path;
}

// Whether `path` is `folder` itself or lies inside it: "/a/app" does not
// contain "/a/app2/x.py". Both must be normalized.
inline bool is_in_folder(std::string_view path, std::string_view folder)
{
	// An empty folder would match every path - never treat it as a filter.
	if (folder.empty() || !path.starts_with(folder))
	{
		return false;
	}

	return path.size() == folder.size()
		|| folder.back() == PATH_SEPARATOR
		|| path[folder.size()] == PATH_SEPARATOR;
}

inline bool is_in_any_folder(std::string_view path, const std::vector<std::string>& folders)
{
	for (const auto& folder : folders)
	{
		if (is_in_folder(path, folder))
		{
			return true;
		}
	}
	return false;
}

// Whether a normalized path belongs to an installed package.
inline bool is_third_party_path(std::string_view path)
{
	for (std::string_view name : {std::string_view("site-packages"), std::string_view("dist-packages")})
	{
		for (size_t at = path.find(name); at != std::string_view::npos; at = path.find(name, at + 1))
		{
			const size_t end = at + name.size();
			if (at > 0 && path[at - 1] == PATH_SEPARATOR && end < path.size() && path[end] == PATH_SEPARATOR)
			{
				return true;
			}
		}
	}
	return false;
}

inline std::string replace_all(const std::string& str, std::string_view from, std::string_view to)
{
	std::string result;
	result.reserve(str.size());

	size_t start = 0;
	for (size_t end = str.find(from); end != std::string::npos; end = str.find(from, start))
	{
		result.append(str, start, end - start);
		result.append(to);
		start = end + from.size();
	}

	result.append(str, start);
	return result;
}
