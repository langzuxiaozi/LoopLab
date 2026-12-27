# 仅供本地 :path 依赖使用，不发布到公共索引。
Pod::Spec.new do |s|
  s.name = 'TidePrice'
  s.version = '1.0.0'
  s.summary = 'Offline currency formatter.'
  s.homepage = 'https://example.org/TidePrice'
  s.author = 'Market'
  s.license = { :type => 'MIT', :text => 'Local example for study.' }
  s.source = { :git => 'https://example.org/TidePrice.git', :tag => s.version.to_s }
  s.source_files = 'Sources/*.{h,m}'
  s.ios.deployment_target = '17.0'
  s.frameworks = 'AppIntents'
end
